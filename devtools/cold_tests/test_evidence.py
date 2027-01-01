"""What a recovery judges, each judgement by itself: the books and Stripe, looked at twice; what Legal and SEO say; what was read from a service; the copy. What only the whole of it shows is in
test_every_day_of_a_business.py, with the real applications."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import b2_adapter
import member_restore
import recovery_books
import recovery_controller
import remote_restore
import test_a_whole_role as whole
import test_recovery_books
import test_recovery_owner
from contradiction import marked
from owner_wire import MEMBERS, Refused

SCOPE = {"account": "acct_x", "mode": "TEST", "accepted": "none"}


class TwoLooks(unittest.TestCase):
    """A disagreement is one only if it stands: Stripe is read again after a pause."""

    def judged(self, x, accepted="none", meanwhile=lambda: None, until=None):
        ledger = [{"kind": "line"}, *({"kind": "event", **{k: v for k, v in e.items() if k != "kind"}} for e in x.events)]
        read = {"finance-log": b"".join(line + b"\n" for line in x.lines), "ledger": ledger}
        self.slept = []
        with patch.object(recovery_controller, "observation", lambda co, m, key, sample: read[key]), patch.object(recovery_controller.time, "sleep", lambda s: (self.slept.append(s), meanwhile())):
            return recovery_controller.judged(NS(root=Path(self.enterContext(tempfile.TemporaryDirectory()))), NS(_call=x.call), SCOPE, 0, lambda: x.at, accepted, until)

    def test_sound_books_are_looked_at_once(self):
        x = test_recovery_books.Company(2)
        self.assertEqual((self.judged(x)[1]["disagree"], self.slept), ([], []))
        self.assertEqual(self.judged(x, until="2026-01-01T00:00:00Z")[1]["books_until"], "2026-01-01T00:00:00Z")  # the gap begins there, whatever is booked later

    def test_it_stands(self):
        x = test_recovery_books.Company(2)
        x.book("F13|pi_nobody", 100)
        with self.assertRaisesRegex(recovery_books.Refused, "books and Stripe disagree") as no:
            self.judged(x)
        self.assertEqual((marked(no.exception), self.slept, len(no.exception.report["disagree"])), (True, [recovery_controller.PAUSE], 1))
        self.assertEqual(len(self.judged(x, no.exception.accept)[1]["disagree"]), 1)

    def test_it_does_not_stand(self):
        """Finance had it a moment before Stripe's list had it."""
        x = test_recovery_books.Company(1)
        x.book("F13|pi_late", 150000)
        self.assertEqual([m["type"] for m in self.judged(x, meanwhile=lambda: x.pay("late", book=False))[1]["missing"]], ["fee of charge"])

    def test_it_is_another_one(self):
        x = test_recovery_books.Company(1)
        x.book("F13|pi_late", 150001)
        with self.assertRaisesRegex(Refused, "the answers of Stripe change") as no:
            self.judged(x, meanwhile=lambda: x.pay("late", book=False))
        self.assertFalse(marked(no.exception))

    def test_a_copy_that_proves_nothing(self):
        for harm in (lambda x: x.lines.pop(2), lambda x: x.lines.__setitem__(1, b"[]"), lambda x: x.book("F13|pi_c0", 1)):
            x = test_recovery_books.Company(1)
            harm(x)
            with self.assertRaises((Refused, recovery_books.Refused)) as no:
                self.judged(x)
            self.assertEqual((marked(no.exception), no.exception.copy), (True, True))

    def test_stripe_that_cannot_be_read_is_no_contradiction(self):
        x = test_recovery_books.Company(1)
        real = x.call
        x.call = lambda method, path, query=None: ("http", 403, {}) if path == "/v1/refunds" else real(method, path, query)
        with self.assertRaisesRegex(recovery_books.Refused, "does not let this key read") as no:
            self.judged(x)
        self.assertEqual((marked(no.exception), no.exception.names), (False, ["refunds 403"]))


class WhatLegalAndSeoSay(unittest.TestCase):
    REF = {"acceptance_id": "a", "doc_id": "d", "version": "1.0", "doc_sha256": "a" * 64}
    HAS = {**REF, "evidence_sufficient": True, "basis_in_force": True}
    AUDIT = {"audit_id": "b", "tenant_id": "t", "status": "completed", "report_sha256": "c" * 64, "reports_of": ["c" * 64]}

    def business(self, acceptance, audits):
        with patch.object(recovery_controller, "observation", lambda co, m, key, sample: {"legal": acceptance, "seo": audits}[m]):
            return recovery_controller.business(None, NS(acceptances=lambda: {"inv": self.REF}))

    def test_sound(self):
        self.assertEqual(self.business(self.HAS, [self.AUDIT]), {"acceptances": 1, "audits": 1, "to_look_at": []})

    def test_a_missing_or_another_acceptance_refuses(self):
        for says in (None, {**self.HAS, "acceptance_id": "x"}, {**self.HAS, "version": "1.1"}, {**self.HAS, "doc_id": "x"}, {**self.HAS, "doc_sha256": "b" * 64}):
            with self.subTest(says), self.assertRaisesRegex(Refused, "does not hold the acceptance") as no:
                self.business(says, [])
            self.assertEqual((marked(no.exception), no.exception.copy, no.exception.names), (False, True, ["invoice inv"]))

    def test_all_else_is_told(self):
        for change in ({"evidence_sufficient": False}, {"basis_in_force": False}):  # Andre has closed a path of Legal: that is no fault of this copy
            self.assertEqual([x["acceptance"] for x in self.business({**self.HAS, **change}, [])["to_look_at"]], ["a"])
        for change, word in (({"status": "interrupted", "report_sha256": None, "reports_of": []}, "interrupted"), ({"status": "running_elsewhere_or_interrupted", "report_sha256": None, "reports_of": []}, "interrupted"), ({"status": "running"}, "state that SEO does not leave behind"),
                             ({"reports_of": []}, "has no report yet"), ({"reports_of": ["d" * 64]}, "made of something else")):
            with self.subTest(change):
                told = self.business(self.HAS, [{**self.AUDIT, **change}])["to_look_at"]
                self.assertEqual([(x["audit"], x["tenant"], word in x["what"]) for x in told], [("b", "t", True)])


class Readings(unittest.TestCase):
    def test_a_late_order_for_an_earlier_reading(self):
        """R39-SPL-2. It came a second time, and long after: the newer reading stays."""
        with tempfile.TemporaryDirectory() as d:
            Path(d, "fin_log.jsonl").write_bytes(b"x")
            o, c = test_recovery_owner.Tests().make(d)
            co = NS(clients={"finance": c}, doc={"boots": {"finance": "b"}})
            order = {"member": "finance", "boot": "b", "action": "recovery-read", "key": "finance-log"}
            self.assertEqual(recovery_controller.observation(co, "finance", "finance-log", 1), b"x")
            Path(d, "fin_log.jsonl").write_bytes(b"xy")
            self.assertEqual(recovery_controller.observation(co, "finance", "finance-log", 2), b"xy")
            self.assertEqual(c.call("/submit", {**order, "sample": 1}), {"state": "PAST", "newest": 2})
            v = c.call("/status", {**order, "sample": 2, "offset": 0})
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


class AWholeRecovery(whole.TheRecovery):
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
