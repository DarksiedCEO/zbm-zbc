"""Round 24 (rt-nemesis small_things: a typo in the portal's domain passed): the domain in the export that ends sitting 1 must be the host the portal's health
was read from. Through the real close of capacity."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs
import sitting_runner as sr
import test_gate5_runner2_round19_end as r19

OTHER = "PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ"
ADDRESS = "CAPACITY_PORTAL_HEALTH_ADDRESS"


class PortalDomain(r19.Base):
    HOST = "portal-example.up.railway.app"

    def file(self, address=None, shown=None):
        def change(b):
            next(s for s in b["services"] if s["service"]["name"] == "client-portal")["domains"]["serviceDomains"] = [(shown or self.HOST) + ":8480"]
        ev = self.capacity(change=change)
        ev["portal_health_read_from"] = "https://%s/health" % self.HOST if address is None else address
        return ev

    def shut(self, ev):
        """(refusal or None, the lines that belong to it)."""
        argv = ["close", "capacity", "--result", "PASS", "--evidence", self.ev(ev), "--run", str(self.run), "--plan", str(self.plan)]
        try:
            with contextlib.redirect_stdout(io.StringIO()), patch.object(sr, "confirm", lambda phrase: None):
                sr.main(argv)
            return None, ""
        except sr.Refused as e:
            return str(e), json.dumps(e.more)

    def test_a_typo_on_either_side_is_refused_in_words_and_the_corrected_file_closes(self):
        self.at_capacity()
        typo = "portal-exampel.up.railway.app"
        for ev, export, read in ((self.file(shown=typo), typo, self.HOST), (self.file("https://%s/health" % typo), self.HOST, typo)):
            got, said = self.shut(ev)
            self.assertEqual(got, OTHER)
            self.assertIn(json.dumps(export), said)
            self.assertIn(json.dumps(read), said)
            self.assertEqual(self.status_of("capacity"), "UNKNOWN")
        got, said = self.shut(self.file())
        self.assertIsNone(got, said)
        self.assertEqual(self.status_of("capacity"), "PASS")

    def test_the_case_of_a_letter_is_no_difference(self):
        self.at_capacity()
        for shown in (self.HOST.title(), "portal\u017f.up.railway.app"):
            self.assertEqual(self.shut(self.file(shown=shown))[0], "BASELINE_VALUE:domains")  # the export's own rule: Railway shows hosts in small letters
        self.assertIsNone(self.shut(self.file("https://%s/health" % self.HOST.upper()))[0])

    def test_only_the_address_of_the_health_page(self):
        self.at_capacity()
        for address in ("", self.HOST, "http://%s/health" % self.HOST, "https://%s" % self.HOST, "https://%s/" % self.HOST, "https://%s/health/" % self.HOST,
                        "https://%s/health\n" % self.HOST, "https://%s:8480/health" % self.HOST, "https://%s.elsewhere/x/health" % self.HOST, "https://%s/health/health" % self.HOST,
                        "https://%s/health?x=1" % self.HOST, "https://%s./health" % self.HOST, "https://localhost/health", 1, [], {}, True):
            with self.subTest(address):
                self.assertEqual(self.shut(self.file(address))[0], ADDRESS)
        without = self.file()
        del without["portal_health_read_from"]
        self.assertEqual(self.shut(without)[0], ADDRESS)
        self.assertIsNone(self.shut(self.file())[0])

    def test_an_admission_run_takes_no_such_key(self):
        run = type("R", (), {"m": {"kind": "admission"}, "chain": []})()
        ev = {"measured_at": rs.captured_at(), "stores": r19.STORES, "portal_health_read_from": "https://%s/health" % self.HOST}
        self.assertEqual(r19.refused(sr.verify, "capacity", ev, self.run, self.frozen, ctx=run), "CAPACITY_SCHEMA")

    def test_a_wrong_end_state_is_still_named_first(self):
        """The export is judged before the address: a portal with no domain at all is the end state's refusal."""
        self.at_capacity()
        ev = self.file("not an address")
        next(s for s in ev["end_state_export"]["services"] if s["service"]["name"] == "client-portal")["domains"]["serviceDomains"] = []
        self.assertEqual(self.shut(ev)[0], "END_STATE_NOT_THE_PLANS:client-portal:domains")


if __name__ == "__main__":
    unittest.main()
