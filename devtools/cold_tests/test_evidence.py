"""R38-CF-1, 4. The proof of the money and of the business in a recovery: one sound set of evidence, written by the real applications (real_business.py), and a table in which exactly ONE thing of it is spoiled. Each has to be
refused, and as a contradiction exactly if it is one. Everything goes through the real provider_scope, reconcile and business_checks. At the end two whole recoveries with
these three and a Stripe that is asked over the wire."""
import copy
import hashlib
import importlib.util
import http.client
import http.server
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import _runtime_path  # noqa: F401
import b2_adapter
import member_restore
import packaged_restore
import provider_recovery
import real_business
import recovery_controller
import recovery_service
import remote_restore
import test_a_whole_role as whole
import test_recovery_owner
from contradiction import marked
from owner_wire import MEMBERS, Refused, canonical
from recovery_money import digest, evidence_id

SOUND, SCOPE = real_business.evidence()  # R39, item 14: written by the real applications, not by hand
AT = SOUND["event"]["created"]  # when the last event was
NOW = AT + 11


def sound(at=None):
    """What Stripe answers, and what the applications hold. at: when the last event was, if it matters."""
    e = copy.deepcopy(SOUND)
    if at is not None:
        e["session"]["created"] += at - AT
        for event in e["events"]:
            event["created"] += at - AT
    return e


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
    return lambda e: relog(e["books"], lambda rows: next(v for k, v in rows[-1]["data"]["ops"] if k == "put" and v["coll"] == "stripe_events")["rec"].update(fields))


class Stripe:
    """later: what the session says from the second time on that it is asked."""

    def __init__(self, evidence):
        self.e, self.asked, self.later = evidence, 0, {}

    def _call(self, method, path, query=None):
        if path == "/v1/account":
            return "ok", 200, self.e["account"]
        if path == "/v1/events":
            high = int(dict(query)["created[lte]"])
            return "ok", 200, {**self.e["page"], "data": [e for e in self.e["events"] if type(e["created"]) is not int or e["created"] <= high]}
        if path.startswith("/v1/checkout/sessions/"):
            self.asked += 1
            return "ok", 200, {**self.e["session"], **(self.later if self.asked > 1 else {})}
        return "ok", 200, self.e["payout" if path.startswith("/v1/payouts/") else "payment"]


def judge(e, later=None):
    """The three, as execute asks them."""
    stripe = Stripe(e)
    stripe.later = later or {}
    v = recovery_controller.provider_scope(stripe, SCOPE, NOW, 0)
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


def of_the_journal(e, change):
    """change: a posting of the journal in the Ledger -> what stands there instead, or None."""
    mine = {x["ledger_event_id"] for x in e["books"]["journal"]["entries"]}
    e["books"]["ledger_events"] = [x for x in ((change(x) if x["event_id"] in mine else x) for x in e["books"]["ledger_events"]) if x]


def fee(**fields):
    return lambda e: e["payment"]["latest_charge"]["balance_transaction"].update({k: v(e["payment"]["latest_charge"]["balance_transaction"]) for k, v in fields.items()})


def other_type(e):
    e["event"]["type"] = "charge.dispute.created"
    booked(type="charge.dispute.created")(e)


C = "payment.latest_charge."
B = C + "balance_transaction."
YES, NO = True, False
# (what, how, a contradiction?)
TABLE = [
    ("another account", ("account.id", "acct_other"), YES), ("no account", ("account.object", "x"), NO), ("an account without a name", ("account.id", None), NO), ("an empty answer for the account", ("account", {}), NO),
    ("the events are of live money", ("event.livemode", True), YES), ("an event of another version", ("event.api_version", "2020-01-01"), YES), ("a type that nobody asked for", other_type, YES), ("no event", ("event.object", "x"), NO),
    ("an event of another payment", ("event.data.object.payment_intent", "pi_other"), YES), ("an event without a name", ("event.id", None), NO), ("an event before the session", ("event.created", 1), NO), ("an event without a time", ("event.created", "100"), NO),
    ("no list of events", ("page.object", "x"), NO), ("a list of something else", ("page.url", "/v1/x"), NO), ("no word whether there are more", ("page.has_more", None), NO),
    ("an event that Finance ignored", booked(status="ignored_unknown"), NO), ("Finance booked another object", booked(object_id="ch_other"), NO), ("Finance booked another type", booked(type="charge.succeeded"), NO), ("Finance has it under another name", booked(event_id="evt_two"), NO), ("Finance has no word on it", booked(status=None), NO),
    # the first look at the session
    ("another session", ("session.id", "cs_other"), YES), ("no session", ("session.object", "x"), NO), ("an empty answer for the session", ("session", {}), NO), ("a session without a time", ("session.created", None), NO), ("the session of another invoice", ("session.client_reference_id", "inv_other"), YES), ("the session of another payment", ("session.payment_intent", "pi_other"), YES), ("a session of live money", ("session.livemode", True), YES),
    ("the session is not paid", ("session.payment_status", "unpaid"), NO), ("the session is in euro", ("session.currency", "eur"), YES), ("the session is over another amount", ("session.amount_total", 149999), YES),
    # and when the money is compared
    *(("later " + what, {field: value}, field != "object") for what, field, value in (("another session", "id", "cs_other"), ("no session", "object", "x"), ("of another invoice", "client_reference_id", "inv_other"), ("of another payment", "payment_intent", "pi_other"), ("of live money", "livemode", True))),
    ("another payment", ("payment.id", "pi_other"), YES), ("no payment", ("payment.object", "x"), NO), ("an empty answer for the payment", ("payment", {}), NO), ("the payment is disputed", (C + "disputed", True), NO), ("a payment of live money", ("payment.livemode", True), YES), ("the payment did not succeed", ("payment.status", "requires_capture"), NO), ("the payment is in euro", ("payment.currency", "eur"), YES),
    ("another amount was received", ("payment.amount_received", 149999), YES), ("the payment of another invoice", ("payment.metadata.invoice_id", "inv_other"), YES),
    ("no charge", ("payment.latest_charge", "ch_test"), NO), ("a charge of live money", (C + "livemode", True), YES), ("the charge of another payment", (C + "payment_intent", "pi_other"), YES), ("the charge is in euro", (C + "currency", "eur"), YES), ("the charge is over another amount", (C + "amount", 149999), YES),
    ("more was given back than paid", (C + "amount_refunded", 150001), YES), ("less was given back than booked", (C + "amount_refunded", 25000), YES), ("more was given back than booked", (C + "amount_refunded", 60000), YES), ("no number for what was given back", (C + "amount_refunded", None), YES),
    ("the fee is not known yet", (C + "balance_transaction", None), NO), ("no fee", (C + "balance_transaction", "txn"), YES), ("the fee is in euro", (B + "currency", "eur"), YES), ("the fee is of another amount", (B + "amount", 149999), YES), ("no number for the fee", (B + "fee", None), YES),
    ("another fee", fee(fee=lambda t: t["fee"] + 1, net=lambda t: t["net"] - 1), YES), ("the rest does not fit the fee", fee(net=lambda t: t["net"] - 1), YES), ("a fee as high as the amount", fee(fee=lambda t: t["amount"], net=lambda t: 0), YES),
    ("the books are only a part", ("books.journal.next_cursor", "x"), NO), ("the books have something more", ("books.x", 1), NO),
    ("another invoice", ("books.invoice.invoice_id", "inv_other"), YES), ("the invoice of another client", ("books.invoice.client_id", "client_other"), YES), ("an invoice in euro", ("books.invoice.currency", "EUR"), YES), ("an invoice over nothing", ("books.invoice.total", "0.00"), YES),
    ("Compliance holds the invoice", ("books.invoice.held_compliance", {"at": "x"}), YES), ("the invoice says another refund", ("books.invoice.refunded", "0.00"), YES), ("the invoice says no refund", lambda e: e["books"]["invoice"].pop("refunded"), YES), ("the invoice says nothing about the refund", ("books.invoice.refunded", None), YES), ("the invoice is not paid", ("books.invoice.status", "issued"), YES),
    ("a posting that the journal does not know", posting, YES), ("one name twice in the Ledger", twice, YES), ("the last refund is not in the journal", ("books.journal.entries", lambda x: x[:-1]), YES), ("no payment in the journal", ("books.journal.entries", lambda x: x[:1]), YES),
    ("a posting is not in the Ledger", lambda e: of_the_journal(e, lambda x: None), YES), ("another content in the Ledger", lambda e: of_the_journal(e, lambda x: {**x, "payload_sha256": "f" * 64}), YES),
    # acceptance, audit and reports
    ("another acceptance", ("acceptance.acceptance_id", "x"), YES), ("the invoice names another acceptance", ("books.invoice.legal_ref.acceptance_id", "x"), YES), ("the acceptance of another document", ("acceptance.doc_id", "x"), YES), ("of another version", ("acceptance.version", "2.0"), YES), ("of another text", ("acceptance.doc_sha256", "f" * 64), YES),
    ("the evidence is not enough", ("acceptance.evidence_sufficient", False), YES), ("no word about the evidence", ("acceptance.evidence_sufficient", None), YES), ("its basis is not in force", ("acceptance.basis_in_force", False), YES), ("another audit", ("audit.audit_id", "x"), YES), ("the audit of another tenant", ("audit.tenant_id", "x"), YES), ("the audit of another invoice", ("audit.invoice_id", "x"), YES),
    ("the audit still runs", ("audit.status", "running"), YES), ("no list of reports", ("reports", None), YES), ("too many reports", ("reports", lambda x: x * 1001), YES), ("an audit without a digest", ("audit.report_sha256", None), YES), ("a digest that is none, on both sides", lambda e: (e["audit"].update(report_sha256="c"), e["reports"][0].update(audit_report_sha256="c")), YES),
    ("the report of another audit", ("reports.0.audit_id", "x"), YES), ("the report of another tenant", ("reports.0.tenant_id", "x"), YES), ("another report than the audit's", ("reports.0.audit_report_sha256", "e" * 64), YES), ("a report without a document", ("reports.0.document_sha256", None), YES),
]
ENDED = {"status": "interrupted", "report_sha256": None, "completed_at": "2026-11-03T00:00:00Z", "interrupted_reason": "RUN_FAILED"}  # an audit that broke off has a table of its own
BROKE_OFF = [("a report nevertheless", {}, None), ("with a digest", {"report_sha256": "c" * 64}, []), ("with a report inside", {"report": {}}, []), ("without an end", {"completed_at": None}, []), ("with an end that is no time", {"completed_at": 5}, []), ("with a reason that is no word", {"interrupted_reason": 5}, []), ("with an empty end", {"completed_at": ""}, []), ("without a reason", {"interrupted_reason": None}, []), ("with an empty reason", {"interrupted_reason": ""}, [])]


class OneThingSpoiled(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: NOW, monotonic=lambda: 0)))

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

    def test_every_state_of_an_audit(self):
        """R12, 1 and 2. What SEO shows after a start is sound by its name; the same state with something in it that SEO never writes is not."""
        none = {"report": None, "report_sha256": None, "completed_at": None}
        listed = {"tenants": [{"tenant_id": SCOPE["tenant"], "finance_client_id": SCOPE["client"]}, {"tenant_id": "zbm", "finance_client_id": None}], "audits": [{"audit_id": "seo-aud-other", "tenant_id": "zbm", "invoice_id": None, "status": "completed"}]}

        def says(scope=SCOPE, reports=(), audit=None, **fields):
            e = sound()
            return recovery_controller.business_checks(e["books"]["invoice"], e["acceptance"], audit or {**e["audit"], **fields}, list(reports), scope)["audit_disposition"]
        rows = sound()["reports"]
        self.assertEqual(says(reports=rows), "COMPLETED_HASH_BOUND_REPORT")
        self.assertEqual(says(), "COMPLETED_NO_REPORT_RENDERED_YET")
        self.assertEqual(says(**none, status="running_elsewhere_or_interrupted"), "STOPPED_IN_THE_MIDDLE_NO_REEXECUTION")
        for fields, reports in (({**none, "status": "running"}, ()), ({**none, "status": "x"}, ()), ({**none, "status": "running_elsewhere_or_interrupted"}, rows), ({**none, "status": "running_elsewhere_or_interrupted", "completed_at": "x"}, ()),
                                ({**none, "status": "running_elsewhere_or_interrupted", "interrupted_reason": "x"}, ()), ({"status": "running_elsewhere_or_interrupted", "completed_at": None}, ()), ({"completed_at": None}, ()), ({"interrupted_reason": "x"}, ())):
            with self.subTest(fields), self.assertRaises(Refused) as no:
                says(reports=reports, **fields)
            self.assertEqual(no.exception.real, ("tenant", "audit"))
        nobody, unknown = {**SCOPE, "audit": None}, {**SCOPE, "audit": None, "tenant": None}
        self.assertEqual(says(nobody, audit=listed), "NO_AUDIT_YET")
        self.assertEqual(says(unknown, audit={**listed, "tenants": listed["tenants"][1:]}), "NO_AUDIT_YET")
        for scope, store, name in ((nobody, {**listed, "audits": [{"audit_id": "a1", "tenant_id": "zbm", "invoice_id": SCOPE["invoice"], "status": "interrupted"}]}, "audit a1 of tenant zbm"), (unknown, listed, "tenant " + SCOPE["tenant"]),
                                   ({**nobody, "tenant": "zbm"}, listed, "tenant " + SCOPE["tenant"]), (nobody, {**listed, "tenants": listed["tenants"][1:]}, "no tenant of this client")):
            with self.subTest(name), self.assertRaises(Refused) as no:
                says(scope, audit=store)
            self.assertEqual((no.exception.names, getattr(no.exception, "real", None)), ([name], None))
        with self.assertRaisesRegex(Refused, "audit inventory"):
            says(nobody, audit={"tenants": []})

    def test_the_form_of_a_request_without_an_audit(self):
        for change, fits in (({}, True), ({"audit": None}, True), ({"audit": None, "tenant": None}, True), ({"tenant": None}, False), ({"audit": ""}, False), ({"audit": False}, False), ({"acceptance": None}, False), ({"client": None, "audit": None}, False), ({"mode": "x"}, False), ({"x": "y"}, False)):
            with self.subTest(change):
                self.assertEqual(packaged_restore.scope_fits({**SCOPE, **change}), fits)

    def test_an_audit_that_broke_off(self):
        e = sound()
        e["audit"].update(ENDED, report=None)
        judge({**e, "reports": []})
        for what, more, reports in BROKE_OFF:
            with self.subTest(what), self.assertRaises(Refused):
                judge({**e, "audit": {**e["audit"], **more}, "reports": e["reports"] if reports is None else reports})


class TheFirstLook(unittest.TestCase):
    """Before a service is asked for anything: the session alone, and the list of the events alone."""

    def test_the_session(self):
        recovery_controller.provider_scope(Stripe(sound()), SCOPE, NOW, 0)
        for field, value in (("id", "cs_other"), ("client_reference_id", "inv_other"), ("payment_intent", "pi_other"), ("livemode", True)):
            e = sound()
            put(e, "session." + field, value)
            with self.subTest(field), self.assertRaisesRegex(ValueError, "of the request") as no:
                recovery_controller.provider_scope(Stripe(e), SCOPE, NOW, 0)
            self.assertTrue(marked(no.exception))
        for answer in (("http", 404, None), ("ok", 201, sound()["session"]), ("http", 200, sound()["session"]), ("ok", 200, [])):
            with self.subTest(answer[:2]), self.assertRaisesRegex(Refused, "read refused|is not at Stripe") as no:
                recovery_controller.provider_scope(NS(_call=lambda *a, answer=answer, **k: answer), SCOPE, NOW, 0)
            self.assertFalse(marked(no.exception))

    def test_another_page_that_took_no_money(self):
        """It was completed and never paid: no money, so nothing to compare. A paid one is another payment."""
        for status, fits in (("unpaid", True), ("paid", False)):
            e = sound()
            e["events"].insert(0, {**e["event"], "id": "evt_page", "type": "checkout.session.completed", "data": {"object": {"id": "cs_another", "object": "checkout.session", "payment_status": status}}})
            v = recovery_controller.provider_scope(Stripe(e), SCOPE, NOW, 0)
            with self.subTest(status):
                if fits:
                    self.assertNotIn("evt_page", v.inventory()["events"])
                else:
                    with self.assertRaisesRegex(ValueError, "there is another payment"):
                        v.inventory()

    def test_the_list_of_the_events(self):
        def events(*rows, more=False):
            """-> what the list makes of these events: (id, created)."""
            e = sound()
            pages = [[{**e["event"], "id": i, "created": t} for i, t in rows]]
            call = Stripe(e)._call
            port = NS(_call=lambda method, path, query=None: ("ok", 200, {**e["page"], "data": pages[0], "has_more": more}) if path == "/v1/events" else call(method, path, query))
            return recovery_controller.provider_scope(port, SCOPE, NOW, 0).inventory()["events"]
        self.assertEqual(list(events(("evt_a", AT + 1), ("evt_b", AT))), ["evt_a", "evt_b"])
        for what, rows, more, word in (("a name twice", [("evt_a", AT)] * 2, False, "identity/order"), ("not in their order", [("evt_a", AT), ("evt_b", AT + 1)], False, "identity/order"), ("after the end", [("evt_a", NOW + 1)], False, "identity/order"), ("a strange name", [("evt_a/b", AT)], False, "identity/order"),
                                      ("too many", [("evt_%d" % n, AT) for n in range(101)], False, "page shape"), ("more, and none is there", [], True, "empty continuation")):
            with self.subTest(what), self.assertRaisesRegex(provider_recovery.Refused, word):
                events(*rows, more=more)


class WhatFinanceSays(unittest.TestCase):
    """Two rules of the recovery are Finance's own: compared with its code here, since the program of the recovery does not import it."""

    def finance(self, name):
        src = Path(__file__).resolve().parents[2] / "services/finance-py/src"
        path = src / name
        spec = importlib.util.spec_from_file_location("finance_" + path.stem, path)
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(src), *sys.path]):
            old = sys.modules.pop("ledger", None)
            spec.loader.exec_module(module)
            sys.modules.pop("ledger", None)
            if old is not None:
                sys.modules["ledger"] = old
        return module

    def test_every_type_that_a_webhook_is_subscribed_for(self):
        """R39-BLA-2. A new one in Finance's list, or one that is gone, ends here until somebody has said what the recovery does about it."""
        self.assertEqual(set(provider_recovery.HEARD), set(self.finance("stripe_webhooks.py").WEBHOOK_EVENTS))
        self.assertEqual(provider_recovery.TYPES, {"checkout.session.completed", "payment_intent.succeeded", "charge.refunded", "refund.failed", "payout.paid", "payout.failed"})

    def test_the_name_of_an_evidence(self):
        theirs = self.finance("intelligences/i10_evidence_audit.py").evidence_id
        for rk in ("fin-je-" + "a" * 40, "fin-je", "x", "fin-JE-1", "fin-abcdefghijklm-1"):
            self.assertEqual(evidence_id(rk, "journal_entry_posted", "b" * 64), theirs(rk, "journal_entry_posted", "b" * 64))

    def test_what_was_only_attempted(self):
        """R39-BLA-3. No money is only what Finance itself takes for an earlier attempt: the name of a posting that it has committed, from before the line that committed it."""
        def judged(rk=None, before=True, named=False):
            e = sound()
            rows = [json.loads(x) for x in e["books"]["finance_log"].splitlines()]
            done, seq = next((n, row["seq"]) for row in rows for n in row["data"].get("evidence", []) if n["event_type"] == "journal_entry_posted")
            eid = evidence_id(rk or done["rk"], "journal_entry_posted", "7" * 64)
            events = e["books"]["ledger_events"]
            at = next(n for n, x in enumerate(events) if x["event_id"].startswith("fin-log-") and x["event_id"].split("-")[3] == str(seq))
            events.insert(at if before else at + 1, {"event_id": eid, "department": "finance", "event_type": "journal_entry_posted", "subject_id": "entry", "payload_sha256": "7" * 64})
            if named:  # a line of the log says that it was done, and the journal does not know it
                relog(e["books"], lambda rows: rows[-1]["data"].setdefault("evidence", []).append({"event_id": eid, "event_type": "journal_entry_posted", "rk": done["rk"], "payload_sha256": "7" * 64}))
            judge(e)
        with patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: NOW, monotonic=lambda: 0)):
            judged()
            for how in ({"rk": "fin-je-" + "0" * 40}, {"before": False}, {"named": True}):
                with self.subTest(how), self.assertRaisesRegex(ValueError, "unmatched_ledger_posting") as no:
                    judged(**how)
                self.assertTrue(marked(no.exception))


class WhatIsRead(unittest.TestCase):
    """R39-CF-1. The second look compares what the checks read, and only that."""

    def look(self, evidence, between=lambda e: None):
        e = evidence
        with patch.object(provider_recovery, "time", NS(sleep=lambda s: between(e), time=lambda: e["event"]["created"] + 11, monotonic=lambda: 0)):
            v = recovery_controller.provider_scope(Stripe(e), self.scope, e["event"]["created"] + 11, 0)
            return v.reconcile(v.inventory(), e["books"])

    def test_a_field_that_is_new_in_every_answer(self):
        real, self.scope, turn = Stripe._call, SCOPE, iter(range(10 ** 6))

        def moving(stripe, method, path, query=None):
            kind, status, value = real(stripe, method, path, query)
            value = {**value, "x": next(turn)}
            if path.startswith("/v1/payment_intents/"):
                charge = value["latest_charge"]
                value.update(latest_charge={**charge, "receipt_url": str(next(turn)), "balance_transaction": {**charge["balance_transaction"], "x": next(turn)}}, metadata={**value["metadata"], "x": next(turn)})
            return kind, status, value
        with patch.object(Stripe, "_call", moving):
            self.look(sound())
            e = sound()
            put(e, C + "amount_refunded", 60000)
            with self.assertRaisesRegex(ValueError, "refund_total") as no:
                self.look(e)
            self.assertTrue(marked(no.exception))
            e, self.scope = real_business.evidence(payout=50000)
            e["payout"]["amount"] = 49999
            with self.assertRaisesRegex(ValueError, "posting_amount_or_account") as no:
                self.look(e)
            self.assertTrue(marked(no.exception))

    def test_every_field_that_a_check_reads_is_kept(self):
        """The answers note who asks them for what: exactly the list, no field too few and none too many."""
        asked = set()

        class Noted(dict):
            def __init__(self, value, way=""):
                super().__init__({k: Noted(v, way + k + ".") if type(v) is dict else v for k, v in value.items()})
                self.way = way

            def get(self, k, other=None):
                asked.add(self.way + k)
                return super().get(k, other)

            def __getitem__(self, k):
                asked.add(self.way + k)
                return super().__getitem__(k)

        def names(fields, way):
            return {x for k, more in fields.items() for x in ({way + k} | (names(more, way + k + ".") if more else set()))}
        e, self.scope = real_business.evidence(payout=50000)
        real = provider_recovery.only
        plain = provider_recovery.json.dumps
        for path, fields in provider_recovery.READ.items():
            asked.clear()

            def noted(value, wanted, fields=fields):
                out = real(value, wanted)
                return Noted(out) if wanted is fields else out

            def dumps(value, **k):  # the digest reads everything; that is no check
                before = set(asked)
                text = plain(value, **k)
                asked.clear()
                asked.update(before)
                return text
            with self.subTest(path), patch.object(provider_recovery, "only", noted), patch.object(provider_recovery.json, "dumps", dumps), patch.object(provider_recovery, "type", lambda v: dict if isinstance(v, dict) else type(v), create=True):
                self.look(copy.deepcopy(e))
                self.assertEqual(asked, names(fields, ""))


class AHold(unittest.TestCase):
    def test_it_is_about_this_payment(self):
        """R12, 3. The last word of Finance's log and the invoice say the same, and yet it is no hold of this payment."""
        books = SOUND["books"]
        payment = next(e for e in books["journal"]["entries"] if e["memo_code"] == "F13")
        hold = {"kind": "refused", "receipt_id": payment["source"]["id"], "payment_entry_id": payment["entry_id"], "amount": "1200.00"}
        e = sound()  # Finance's own log knows nothing of it
        e["books"]["invoice"]["held_compliance"] = hold
        with patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: NOW, monotonic=lambda: 0)), self.assertRaisesRegex(ValueError, "invoice hold"):
            judge(e)
        for change, fits in (({}, True), ({"kind": "unverified"}, True), ({"kind": "x"}, False), ({"receipt_id": "x"}, False), ({"payment_entry_id": "x"}, False), ({"amount": "1.00"}, False)):
            e = sound()
            held = {**hold, **change}
            e["books"]["invoice"]["held_compliance"] = held
            relog(e["books"], lambda rows, held=held: [v["rec"].update(held_compliance=held) for row in rows for k, v in row["data"].get("ops", []) if k == "put" and v["coll"] == "invoices"])
            with self.subTest(change), patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: NOW, monotonic=lambda: 0)):
                if fits:
                    judge(e)
                    continue
                with self.assertRaisesRegex(ValueError, "invoice hold") as no:
                    judge(e)
                self.assertTrue(marked(no.exception))


class NoRefund(unittest.TestCase):
    def test_absent_and_only_absent(self):
        """R39-BLA-1. Finance writes the field with the first refund. Without one it is not there, or 0.00 after one that failed; everything else is no form of Finance."""
        e, scope = real_business.evidence(refunds=())
        self.assertNotIn("refunded", e["books"]["invoice"])
        now = e["event"]["created"] + 11
        with patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda: now, monotonic=lambda: 0)):
            for value, fits in (("absent", True), ("0.00", True), (None, False), ("", False), ("0", False), (0, False), ("0.01", False)):
                books = copy.deepcopy(e["books"])
                if value != "absent":
                    books["invoice"]["refunded"] = value
                v = recovery_controller.provider_scope(Stripe(e), scope, now, 0)
                with self.subTest(value):
                    if fits:
                        v.reconcile(v.inventory(), books)
                        continue
                    with self.assertRaisesRegex(ValueError, "invoice readback") as no:
                        v.reconcile(v.inventory(), books)
                    self.assertTrue(marked(no.exception))


class Payouts(unittest.TestCase):
    """Books of the real Finance with one payout (real_business.evidence), and one word of Stripe about it changed."""

    def test_each_payout_is_compared(self):
        paid = real_business.evidence(payout=50000)
        came_back = real_business.evidence(payout=50000, fails=True)
        for (e, scope), what, change, word in (
            (paid, "as it is", {}, None), (came_back, "it came back", {}, None), (paid, "another amount", {"amount": 49999}, "posting_amount_or_account"), (paid, "Stripe says that it failed", {"status": "failed"}, "payout_total"),
            (paid, "it is still on its way", {"status": "in_transit"}, "payout_total"), (came_back, "Stripe says that it was paid", {"status": "paid"}, "payout_total"), (paid, "in euro", {"currency": "eur"}, "payout binding"), (paid, "over nothing", {"amount": 0}, "payout_flow"), (paid, "no payout", {"object": "x"}, "that is none"),
        ):
            with self.subTest(what), patch.object(provider_recovery, "time", NS(sleep=lambda s: None, time=lambda e=e: e["event"]["created"] + 11, monotonic=lambda: 0)):
                stripe = Stripe({**e, "payout": {**e["payout"], **change}})
                v = recovery_controller.provider_scope(stripe, scope, e["event"]["created"] + 11, 0)
                if word is None:
                    self.assertEqual(v.reconcile(v.inventory(), e["books"])["state"], "RECONCILED_CLOSED")
                    continue
                with self.assertRaisesRegex(ValueError, word) as no:
                    v.reconcile(v.inventory(), e["books"])
                self.assertEqual(marked(no.exception), word != "that is none")


class Readings(unittest.TestCase):
    def test_a_late_order_for_an_earlier_reading(self):
        """R39-SPL-2. It came a second time, and long after: the newer reading stays."""
        with tempfile.TemporaryDirectory() as d:
            Path(d, "fin_log.jsonl").write_bytes(b"x")
            o, c = test_recovery_owner.Tests().make(d)
            recovery_controller.bind(c, "finance", "b", test_recovery_owner.Tests().profile())
            co = NS(clients={"finance": c}, doc={"boots": {"finance": "b"}})
            order = {"member": "finance", "boot": "b", "action": "recovery-read", "key": "finance-log"}
            self.assertEqual(recovery_controller.observation(co, "finance", "finance-log", 1), b"x")
            Path(d, "fin_log.jsonl").write_bytes(b"xy")
            self.assertEqual(recovery_controller.observation(co, "finance", "finance-log", 0), b"xy")
            self.assertEqual(c.call("/submit", {**order, "sample": 1}), {"state": "PAST"})
            v = c.call("/status", {**order, "sample": 0, "offset": 0})
            self.assertEqual((v["state"], v["bytes"]), ("DONE", 2))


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
        self.before = files["finance"]["fin_log.jsonl"].count(b'"coll":"stripe_events"')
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

    def booked(self):
        """What came in during the recovery."""
        return super().booked() - self.before

    def books(self, events, eid):
        self.events.append(eid)
        with (events.o.source / "fin_log.jsonl").open("ab") as f:
            f.write(self.line)
        return {"event_id": eid}

    def test_sound_evidence_opens(self):
        s = self.role()
        self.goes_well(s, 1)
        self.assertEqual(self.events, [self.e["event"]["id"]])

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
