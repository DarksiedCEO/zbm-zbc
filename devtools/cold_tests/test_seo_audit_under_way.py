"""R40-SPL-3. An audit of SEO is under way when a backup, a release or a reopening stops SEO. A backup waits for it, within its window; a stop that comes nevertheless ends it as SEO's own `interrupted`, with a clean
receipt and in time, and the business opens again by itself. With the real SEO behind its real server and the bootstrap of the image (native_entrypoint.py), and with the walk of the whole business."""
import contextlib
import http.client
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import condition
import coordinator
import real_business
import test_real_applications as real
import test_would_start_again as night
from clean_receipt import python_receipt
from owner import Owner
from owner_wire import Refused

setUpModule = real.setUpModule
SERVICES = _runtime_path.REPOSITORY / "services"
STOP = 40  # Owner.stop
# The bootstrap as it is in the image; only the place of the code is another one, and the web is a site that is on this computer.
CHILD = """
import sys, time
cold, services, way = sys.argv[1:4]
sys.path[:0] = [services + "/seo-py/src", services + "/seo-py/tests", cold]
import native_entrypoint
import fixture_server, helpers, ports
native_entrypoint.APP_PATHS["seo"] = services + "/seo-py/src"
site = fixture_server.FixtureServer()
fixture_server.install_site(site)
def silent(h):
    time.sleep(600)
def slow(h):
    time.sleep(4)
    h.close_connection = True
for p in list(site.routes):
    if way in ("silent", "trickles", "slow") and "robots" not in str(p):
        site.routes[p] = {"silent": silent, "trickles": fixture_server.drip(.5, 9000), "slow": slow}[way]
usual = ports.Ports.default
def default(cls, settings=None):
    p = usual(settings)
    p.fetcher, p.compliance = site.site_fetcher(timeout_s=10), helpers.PassingCompliance()
    if way == "deaf":
        def fetch(*a, **k):
            time.sleep(600)
        p.fetcher.fetch = p.fetcher.robots = fetch
    return p
ports.Ports.default = classmethod(default)
import service
S, ended = service.SeoService, []
run, view = S._execute_audit, S.audit_view
def one_after_the_other(self, *a, **k):
    if ended:  # the second one of the same request
        self.ports.fetcher.fetch = self.ports.fetcher.robots = lambda *a, **k: time.sleep(600)
    v = run(self, *a, **k)
    ended.append(1)
    print("ONE_HAS_ENDED", flush=True)
    time.sleep(12)
    return v
def done_at_this_moment(self, tid, aid, full=True):
    v = view(self, tid, aid, full)
    if v["status"] == "completed" and aid in self.running_audits:
        print("ONE_HAS_ENDED", flush=True)
        time.sleep(12)
    return v
if way == "between":
    S._execute_audit = one_after_the_other
if way == "done":
    S.audit_view = done_at_this_moment
sys.modules.pop("api", None)
sys.modules.pop("serve", None)
raise SystemExit(native_entrypoint.main(["seo", "owner-1"]))
"""


class TheRealSeo(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.base = Path(base.name)
        for n in ("ledger", "seo", "out"):
            (self.base / n).mkdir(mode=0o700)
        self.ports = {n: real_business.free() for n in (*real_business.APPS, "stripe")}
        self.ledger = real_business.Process("ledger", {"data": str(self.base / "ledger"), "outside": str(self.base / "out"), "ports": self.ports, "tokens": {}})
        self.addCleanup(self.ledger.end)
        self.service, self.andre, self.caller, self.timetable = (secrets.token_hex(24) for _ in range(4))

    def start(self, way, profile="existing-store"):
        key = self.base / "out" / "key"
        if not key.exists():
            key.write_text(secrets.token_hex(32) + "\n")
            key.chmod(0o600)
        env = {"PATH": os.environ["PATH"], "HOME": str(self.base), "PYTHONDONTWRITEBYTECODE": "1", "COLD_INSTANCE": "c" * 32, "ZBM_STARTUP_PROFILE": profile, "SEO_SERVICE_TOKEN": self.service, "SEO_ANDRE_APPROVAL_TOKEN": self.andre,
               "SEO_CALLER_TOKENS": json.dumps({"dashboard": self.caller, "scheduler": self.timetable}), "SEO_NON_PRODUCTION": "1", "SEO_INVOICE_VERIFICATION": "trust", "SEO_DATA_DIR": str(self.base / "seo"), "SEO_LOG_HASH_KEY_FILE": str(key),
               "SEO_BIND_ADDR": "127.0.0.1", "SEO_PORT": str(self.ports["seo"]), "LEDGER_SERVICE_URL": "http://127.0.0.1:%d" % self.ports["ledger"], "LEDGER_SERVICE_TOKEN": "l" * 40}
        self.out = open(self.base / "out" / "log", "w+")
        self.addCleanup(self.out.close)
        self.p = subprocess.Popen([sys.executable, "-B", "-W", "ignore", "-c", CHILD, str(_runtime_path.RUNTIME), str(SERVICES), way], env=env, stdout=self.out, stderr=subprocess.STDOUT, start_new_session=True)
        self.addCleanup(lambda p=self.p: p.poll() is None and (p.kill(), p.wait()))
        end = time.monotonic() + 40
        while True:
            try:
                return self.ask("GET", "/seo/v1/status")
            except OSError:
                if self.p.poll() is not None or time.monotonic() > end:
                    self.fail(self.log())
                time.sleep(.1)

    def log(self):
        return Path(self.out.name).read_text()

    def ask(self, method, path, body=None, timeout=120, who=None):
        c = http.client.HTTPConnection("127.0.0.1", self.ports["seo"], timeout=timeout)
        try:
            c.request(method, path, None if body is None else json.dumps(body), {"Authorization": "Bearer " + self.service, "X-SEO-Caller-Token": who or self.caller, "X-Andre-Approval-Token": self.andre, "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    def audit(self, way, profile="normal"):
        """An audit of two pages is under way."""
        self.start(way, profile)
        if profile == "normal":
            self.assertEqual(self.ask("POST", "/seo/v1/tenants", {"request_id": str(uuid.uuid4()), "tenant_id": "acme", "kind": "client"})[0], 201)
            self.assertEqual(self.ask("POST", "/seo/v1/tenants/acme/domains", {"request_id": str(uuid.uuid4()), "domains": ["site.test"]})[0], 200)
            self.assertEqual(self.ask("POST", "/seo/v1/tenants/acme/finance-client", {"request_id": str(uuid.uuid4()), "finance_client_id": "acme"})[0], 200)
        said = []

        def asks():
            try:
                said.append(self.ask("POST", "/seo/v1/tenants/acme/audits", {"request_id": str(uuid.uuid4()), "domain": "site.test", "scheme": "http", "paths": ["/", "/about"], "invoice_id": "fin-inv-" + "0" * 26}))
            except (OSError, ValueError, http.client.HTTPException) as exc:
                said.append(exc)
        threading.Thread(target=asks, daemon=True).start()
        end = time.monotonic() + 20
        while not self.audits():
            self.assertTrue(time.monotonic() < end and not said, (said, self.log()))
            time.sleep(.05)
        return said

    def audits(self):
        """The question of the real supervisor."""
        o = NS(member="seo", headers=lambda: {"Authorization": "Bearer " + self.service, "X-SEO-Caller-Token": self.caller}, req=lambda path, headers, seconds: self.ask("GET", path, timeout=seconds))
        return Owner.audits(o)

    def stop(self):
        began = time.monotonic()
        os.killpg(self.p.pid, signal.SIGTERM)
        code = self.p.wait(STOP)
        took = time.monotonic() - began
        self.assertEqual(code, 143, self.log())
        return python_receipt(self.log(), self.p.pid, "c" * 32, "seo", "owner-1"), took

    def test_a_stop_ends_it_as_interrupted(self):
        for way, left in (("silent", 0), ("trickles", 0), ("deaf", 1)):
            with self.subTest(way):
                self.doCleanups()
                self.setUp()
                self.audit(way)
                proof, took = self.stop()
                self.assertEqual((proof["audits_cut_off"], proof["audits_left"]), (1, left))
                self.assertLess(took, STOP - 5)
                self.start("quick")  # as the supervisor starts an existing store: it is whole
                audits = self.ask("GET", "/seo/v1/tenants/acme/audits")[1]
                self.assertEqual([(a["status"], a["interrupted_reason"]) for a in audits], [("interrupted", "PROCESS_LOST")])
                self.assertEqual(self.ask("GET", "/seo/v1/audit/integrity")[1]["integrity"]["ok"], True)
                # it is run once more, under the same invoice, and a quiet stop is what it was
                code, done = self.ask("POST", "/seo/v1/tenants/acme/audits", {"request_id": str(uuid.uuid4()), "domain": "site.test", "scheme": "http", "paths": ["/", "/about"], "invoice_id": "fin-inv-" + "0" * 26})
                self.assertEqual((code, done["status"]), (201, "completed"))
                proof, took = self.stop()
                self.assertEqual((proof["audits_cut_off"], proof["audits_left"]), (0, 0))
                self.assertLess(took, 9)

    def test_one_request_with_several_audits(self):
        """R41-SPL-1: SEO's own job runs one audit after the other. The stop comes when none is running, and the next one begins; or when one is just done."""
        for way, stands in (("between", ["completed", "interrupted"]), ("done", ["completed"])):
            with self.subTest(way):
                self.doCleanups()
                self.setUp()
                self.start(way, "normal")

                def do(path, code, who=None, **body):
                    said = self.ask("POST", "/seo/v1/" + path, {"request_id": str(uuid.uuid4()), **body}, who=who)
                    self.assertEqual(said[0], code, said)
                do("tenants", 201, tenant_id="own", kind="own")
                do("tenants/own/domains", 200, domains=["site.test"])
                for paths in (["/"], ["/", "/about"])[:len(stands)]:
                    do("tenants/own/schedules", 201, domain="site.test", scheme="http", paths=paths, every_days=1)

                def tick():
                    with contextlib.suppress(OSError, ValueError, AssertionError, http.client.HTTPException):
                        do("jobs/schedule-tick/run", 200, self.timetable)
                threading.Thread(target=tick, daemon=True).start()
                end = time.monotonic() + 60
                while "ONE_HAS_ENDED" not in self.log():
                    self.assertLess(time.monotonic(), end, self.log())
                    time.sleep(.05)
                proof, took = self.stop()
                self.assertEqual(proof["audits_cut_off"], len(stands) - 1)
                self.assertLess(took, STOP - 5)
                self.start("quick")
                self.assertEqual(sorted(a["status"] for a in self.ask("GET", "/seo/v1/tenants/own/audits")[1]), stands)
                self.assertEqual(self.ask("GET", "/seo/v1/audit/integrity")[1]["integrity"]["ok"], True)

    def test_the_ledger_is_away_at_that_moment(self):
        self.audit("silent")
        self.ledger("goes_away", 0)
        self.assertEqual(self.stop()[0]["audits_cut_off"], 1)
        self.ledger("goes_away", None)
        self.start("quick")
        self.assertEqual([a["status"] for a in self.ask("GET", "/seo/v1/tenants/acme/audits")[1]], ["running_elsewhere_or_interrupted"])  # SEO's own word for it, and its own job records it
        self.assertEqual(self.ask("GET", "/seo/v1/audit/integrity")[1]["integrity"]["ok"], True)

    def test_one_that_ends_in_time_is_not_cut_off(self):
        said = self.audit("slow")
        end = time.monotonic() + 60
        while not said and time.monotonic() < end:
            time.sleep(.1)
        self.assertEqual((said[0][0], self.audits()), (201, 0))


class ANight(real.Books):
    happens = real.TheWalk.happens
    open, night = night.ANight.open, night.ANight.night

    def test_a_backup_waits_for_it_and_not_for_ever(self):
        c, r = self.open()
        o, asked = self.owners["seo"], []

        def under_way(self_, n=[3]):  # noqa: B006
            if self_.member != "seo":
                return 0
            asked.append([x.front.opened for x in self.owners.values()])
            n[0] -= 1
            return int(n[0] >= 0)
        with patch.object(real.RealOwner, "audits", under_way):
            self.assertEqual(self.night(c), (None, None))
        self.assertEqual((len(asked), asked), (4, [[True] * 5] * 4))
        self.soon(lambda: all(self.gates(c)), 200)
        self.shift += 86400
        # one that does not end: the window is over, the backup comes all the same, SEO's process ends with the audit, and all are open again by themselves
        r.ask("seo", "our_own", "ours")
        lost = r.ask("seo", "audit_runs", "ours", None)
        self.assertEqual(o.audits(), 1)
        with patch.object(coordinator, "APPLICATION", 20):
            self.assertEqual(self.night(c), (None, None))
        self.soon(lambda: all(self.gates(c)), 200)
        self.assertEqual((self.gates(c), self.w.noes, o.audits()), ([True] * 6, [], 0))
        r.ask("seo", "next_job")
        state = json.loads(r.route("seo", "GET", "/seo/v1/tenants/ours/audits/" + lost, o.headers())[1])
        self.assertEqual(state["status"], "interrupted")

    def test_the_question_of_the_supervisor(self):
        def owner(answer, member="seo"):
            def req(*a):
                if isinstance(answer, Exception):
                    raise answer
                return 200, answer
            return NS(member=member, headers=dict, req=req)
        self.assertEqual([Owner.audits(owner(x)) for x in ({"audits_running": 2}, {"audits_running": 0}, {}, OSError(), ValueError())], [2, 0, 0, 0, 0])
        self.assertEqual(Owner.audits(owner({"audits_running": 2}, "legal")), 0)
        with self.assertRaises(Refused):  # a lack of ours is not taken for silence
            Owner.audits(owner(Refused("member service token missing")))
        self.assertIn("audit", condition.AUDIT)


for name in [n for n in dir(real.Books) if n.startswith("test_")]:
    setattr(ANight, name, None)

if __name__ == "__main__":
    unittest.main()
