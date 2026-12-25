"""Gate 5 sitting runner, round 11 (eng-gate5-runner2, Dec 21 2026): red team #11 fixes.

Brief /home/claude/briefs/gate5-runner2-round11.md ("Must fix" and "Small" items only). Red team #11: AEGIS run
runner11-5fde006-20261222T053842Z. Threat model as in round 6.

Claims, worded exactly: the tests in this file fail or error on 5fde0065, EXCEPT the tests whose names start with
`test_positive_control_` (they pass on 5fde0065 too and only pin behaviour that must keep working) AND EXCEPT the class
MutagenRT11: its tests pin behaviour 5fde0065 already had (they pass there); their claim is only that each fails with
its named rt-mutagen #11 mutant applied to the head. Per-test results:
/home/claude/notes/gate5-runner2/r11/round11-tests-on-5fde0065.log and mutants-r11.log.
Offline and synthetic only: no Railway, no network, no keychain (the in-memory key store is injected); the founder's
typing is simulated through the sr.confirm and sr.read_fingerprint seams; Legal's /health bodies are built by legal-py's
own LegalService.health() in a child process (nothing is served), and the heartbeat's curl is a fake on PATH.
"""

import copy
import datetime as dt
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
GATE5 = REPO / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import capacity_report  # noqa: E402
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import chain_pass  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_gate5_runner2_round9 import Exact, live  # noqa: E402
from table_pins import K  # noqa: E402

U = dt.timezone.utc
now_canonical = r10.now_canonical
new_ids = r10.new_ids


def at(seconds):
    return (dt.datetime.now(U) + dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Admission(Exact, r4.Base):
    """An admission run bound to a completed sitting 1 (helpers as in round 10's TwoSittings)."""
    complete_sitting1 = r10.TwoSittings.complete_sitting1
    admission_plan = r10.TwoSittings.admission_plan
    adm_dir = r10.TwoSittings.adm_dir
    init_adm = r10.TwoSittings.init_adm
    adm = r10.TwoSittings.adm

    def setUp(self):
        super().setUp()
        p = patch.object(sr, "open_blockers", lambda n: [])  # D14/D16 resolved for the admission run (simulated)
        p.start()
        self.addCleanup(p.stop)

    def bound(self, upto=None):
        """A completed sitting 1 (self.run) and an initialised admission run with the steps before `upto` PASS."""
        ids = self.complete_sitting1()
        self.adm_plan, self.post = self.admission_plan(ids)
        self.d = self.adm_dir()
        self.assertEqual(self.init_adm(self.adm_plan, self.d, self.run), 0)
        steps = ["baseline", "decisions", "capacity", "admission"]
        if upto is not None:
            chain_pass(self.d, self.adm_plan, *steps[:steps.index(upto)])
        return ids

    def state(self, d=None):
        return sr.chain_state(sr.load_chain(d or self.d, *sr.load_manifest(d or self.d)))

    def stop_sitting1_at(self, prefix, how="file"):
        """sr.confirm seam: when the phrase starts with `prefix`, sitting 1 is stopped (its plain STOP file, or the
        key-store STOP latch `stop` writes first) while the confirmation is on screen."""
        def confirm(phrase):
            if phrase.startswith(prefix):
                if how == "file":
                    (self.run / "STOP").write_text("{}")
                else:
                    self.ks.set_stop(sr.load_manifest(self.run)[0]["run_id"])
        return patch.object(sr, "confirm", confirm)


# =========================================================================== 1. sitting-1 binding at commit
class Sitting1AtCommit(Admission):
    """rt-revenant stale-state-accepted:1598, rt-blackout fail-open:1598, rt-splitsecond toctou-window:1598 (high):
    sitting 1 stopped while an admission confirmation is on screen; the PASS committed anyway."""

    def test_stop_file_during_close_confirmation_refuses_and_stops_this_run_too(self):
        self.bound(upto="admission")
        self.adm(self.d, self.adm_plan, "begin", "admission")
        with self.stop_sitting1_at("CLOSE admission"):
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "close", "admission", "--result",
                             "PASS", "--evidence", self.ev(r10.att("admission", self.d)))
        self.assertEqual(self.state()["admission"], "FAIL")  # round 19
        self.assertNotIn("run", sr.status(self.d))

    def test_latch_during_close_confirmation_refuses(self):
        self.bound(upto="capacity")
        self.adm(self.d, self.adm_plan, "begin", "capacity")
        cap = {"measured_at": now_canonical(),
               "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
        with self.stop_sitting1_at("CLOSE capacity", how="latch"):
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "close", "capacity", "--result",
                             "PASS", "--evidence", self.ev(cap))
        self.assertEqual(self.state()["capacity"], "FAIL")

    def test_stop_file_during_begin_confirmation_begins_nothing(self):
        self.bound(upto="baseline")
        with self.stop_sitting1_at("BEGIN baseline"):
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "begin", "baseline")
        self.assertNotIn("baseline", self.state())

    def test_stop_between_decisions_unknown_and_its_pass_inside_begin(self):
        self.bound(upto="decisions")
        real = sr.verify_facts

        def verify_facts(kind, *a, **k):
            if kind == "decisions":  # after the UNKNOWN record, before the PASS record (the step closes in begin)
                (self.run / "STOP").write_text("{}")
            return real(kind, *a, **k)
        with patch.object(sr, "verify_facts", verify_facts):
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "begin",
                             "decisions")
        self.assertEqual(self.state()["decisions"], "FAIL")
        self.assertFalse(any(r["status"] == "PASS" and r["step"] == "decisions"
                             for r in sr.load_chain(self.d, *sr.load_manifest(self.d))))

    def test_sitting1_lock_is_held_from_the_check_through_the_record(self):
        self.bound(upto="baseline")
        seen = []
        real = sr.Run._write

        def write(run, *a, **k):
            try:  # what `stop` on sitting 1 would need: its exclusive lock
                with sr.RunLock(self.run):
                    seen.append("TAKEN")
            except sr.Refused as e:
                seen.append(str(e))
            return real(run, *a, **k)
        with patch.object(sr.Run, "_write", write), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.1):
            self.assertEqual(self.adm(self.d, self.adm_plan, "begin", "baseline"), 0)
        self.assertEqual(seen, ["RUN_LOCKED"])

    def test_positive_control_admission_run_still_completes(self):
        """Positive control (holds on 5fde0065 too): nothing stopped, the admission run completes."""
        self.bound(upto="admission")
        self.adm(self.d, self.adm_plan, "begin", "admission")
        self.assertEqual(self.adm(self.d, self.adm_plan, "close", "admission", "--result", "PASS", "--evidence",
                                  self.ev(r10.att("admission", self.d))), 0)
        self.assertEqual(sr.status(self.d)["run"], "ADMISSION_RUN_COMPLETE")


class Sitting1StatusAndOrder(Admission):
    """rt-counterfeit vacuous-success-condition:1846 (status), rt-blackout failure-unhandled:1598 (info)."""

    def status_exit(self, d):
        return self.call("status", run=d)

    def test_status_shows_a_valid_binding(self):
        self.bound(upto="baseline")
        st = sr.status(self.d)
        self.assertEqual((st["sitting1"], st["stopped"]), ("VALID", False))
        self.assertEqual(self.status_exit(self.d), 0)

    def test_status_reports_binding_broken_and_exits_2(self):
        self.bound(upto="admission")
        (self.run / "STOP").write_text("{}")
        st = sr.status(self.d)
        self.assertEqual((st["sitting1"], st["stopped"], st["chain"]), ("BINDING_BROKEN:SITTING1_STOPPED", True,
                                                                         "VALID"))
        self.assertNotIn("run", st)
        self.assertEqual(self.status_exit(self.d), 2)

    def test_status_busy_while_sitting1_is_locked(self):
        self.bound(upto="baseline")
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.1), sr.RunLock(self.run):
            st = sr.status(self.d)
            self.assertEqual((st["sitting1"], st["stopped"]), ("BUSY", False))
            self.assertEqual(self.status_exit(self.d), 3)

    def unreadable(self):
        """sitting 1's directory cannot be opened (EACCES; the tests run as root, so the open is made to fail)."""
        real = sr.RunLock.__enter__
        s1 = self.run.resolve()

        def enter(lock):
            if Path(lock.d) == s1:
                raise PermissionError(13, "Permission denied")
            return real(lock)
        return patch.object(sr.RunLock, "__enter__", enter)

    def test_unreadable_sitting1_is_a_typed_refusal(self):
        self.bound(upto="baseline")
        with self.unreadable():
            self.assertExact("SITTING1_UNREADABLE", self.adm, self.d, self.adm_plan, "begin", "baseline")
            self.assertEqual(sr.status(self.d)["sitting1"], "UNREADABLE:SITTING1_UNREADABLE")
        self.assertNotIn("baseline", self.state())

    def test_close_fail_does_not_need_sitting1(self):
        self.bound(upto="baseline")
        self.adm(self.d, self.adm_plan, "begin", "baseline")
        with self.unreadable():
            self.assertEqual(self.adm(self.d, self.adm_plan, "close", "baseline", "--result", "FAIL"), 2)
        self.assertEqual(self.state()["baseline"], "FAIL")

    def test_own_stop_file_is_made_durable_before_sitting1_is_read(self):
        self.bound(upto="baseline")
        (self.d / "STOP").write_text("{}")
        with self.unreadable():
            self.assertExact("RUN_STOPPED", self.adm, self.d, self.adm_plan, "begin", "baseline")
        self.assertTrue(sr.load_chain(self.d, *sr.load_manifest(self.d)).stop_recorded)
        self.assertIsNotNone(self.ks.get_stop(sr.load_manifest(self.d)[0]["run_id"]))


# =========================================================================== 2. Legal heartbeat, top-level status
LEGAL_BODY = r'''
import json, sys, types
sys.path.insert(0, sys.argv[1])
try:
    import httpx  # noqa: F401
except ImportError:
    sys.modules['httpx'] = types.ModuleType('httpx')  # only network calls use it; none is made here
import service
Stub = type('Stub', (service.LegalService,), {'rules_version': 3, 'current': None})
out = {}
for name, closed, degraded, key, unset in json.loads(sys.argv[2]):
    s = object.__new__(Stub)
    s._closed = closed
    s.log = types.SimpleNamespace(fault=None, in_memory=False)
    s.apply_fault = None
    s.replay_quarantine = [{'seq': 7}] if degraded else []
    s.quarantine_acks = set()
    s.rules_pinned = True
    s.ports = types.SimpleNamespace(counsel=object())
    s.reconcile_mode = 'off'
    s.reconcile_required = False
    s.cfg = types.SimpleNamespace(link_tag_key=(b'k' * 32) if key else None,
                                  link_tag_problem=None if key else 'off: LEGAL_LINK_TAG_KEY is not set')
    body = service.LegalService.health(s)
    if unset:  # the /health route (api.py): an unset optional caller turns ok into warning, keeps status first
        body = {**body, 'status': 'warning' if body['status'] == 'ok' else body['status'],
                'warnings': ['optional_caller_unset:' + c for c in unset]}
    out[name] = body
print(json.dumps(out))
'''


class LegalHeartbeat(unittest.TestCase):
    """rt-counterfeit health-check-hollow:railway.md:992 (high) and :1007 (review): the documented heartbeat read
    Legal's status from the whole body, so the nested link_tags "ok" kept both pings going while Legal was degraded
    or a caller token was unset. The exact documented command runs here with a fake curl."""

    FAKE_CURL = r"""#!/bin/sh
for a in "$@"; do url="$a"; done
case "$url" in
  *legal.railway.internal*) printf %s "$LEGAL_BODY";;
  *compliance.railway.internal*) printf %s '{"status":"ok"}';;
  *finance.railway.internal*) printf %s '{"status":"ok","compliance_holds_open":0}';;
  *) echo "$url" >> "$PINGS";;
esac
"""
    ALIVE, CONFIG = "https://hb.example/alive", "https://hb.example/config"

    @classmethod
    def setUpClass(cls):
        cases = [("ok", False, False, True, []), ("degraded", False, True, True, []),
                 ("closed", True, False, True, []), ("warning", False, False, True, ["compliance_38"]),
                 ("degraded_unset", False, True, True, ["client_portal"]), ("ok_no_key", False, False, False, [])]
        r = subprocess.run([sys.executable, "-I", "-B", "-c", LEGAL_BODY, str(REPO / "services/legal-py/src"),
                            json.dumps(cases)], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr[-2000:]
        cls.bodies = json.loads(r.stdout)

    def command(self):
        text = (REPO / "docs/deploy/railway.md").read_text()
        step = text.split("**E. ", 1)[1].split("**F. ", 1)[0]
        lines = [ln.strip() for ln in step.splitlines() if ln.strip().startswith("sh -c '") and "HEARTBEAT_URL" in ln]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def pings(self, body):
        d = Path(tempfile.mkdtemp())
        try:
            curl = d / "curl"
            curl.write_text(self.FAKE_CURL)
            curl.chmod(0o755)
            env = {"PATH": f"{d}:/usr/bin:/bin", "PINGS": str(d / "pings"), "HEARTBEAT_URL": self.ALIVE,
                   "HEARTBEAT_CONFIG_URL": self.CONFIG, "LEGAL_BODY": json.dumps(body, separators=(",", ":"))}
            argv = shlex.split(self.command())
            self.assertEqual(argv[:2], ["sh", "-c"])
            subprocess.run(argv, env=env, capture_output=True, timeout=30)
            return sorted((d / "pings").read_text().split()) if (d / "pings").exists() else []
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_positive_control_bodies_carry_the_nested_ok(self):
        """Positive control (holds on 5fde0065 too). The bodies are the real ones: legal-py's link_tags says "ok"
        once the key is set (the writer sets it)."""
        self.assertEqual((self.bodies["degraded"]["status"], self.bodies["degraded"]["link_tags"]["status"]),
                         ("degraded", "ok"))
        self.assertEqual(list(self.bodies["warning"])[0], "status")

    def test_degraded_or_closed_legal_stops_both_pings(self):
        for name in ("degraded", "closed", "degraded_unset"):
            with self.subTest(name):
                self.assertEqual(self.pings(self.bodies[name]), [])

    def test_warning_stops_the_configuration_ping_only(self):
        self.assertEqual(self.pings(self.bodies["warning"]), [self.ALIVE])

    def test_positive_control_ok_pings_both(self):
        """Positive control (holds on 5fde0065 too)."""
        self.assertEqual(self.pings(self.bodies["ok"]), sorted([self.ALIVE, self.CONFIG]))
        self.assertEqual(self.pings(self.bodies["ok_no_key"]), sorted([self.ALIVE, self.CONFIG]))

    def test_warning_without_a_readable_warnings_list_is_not_pinged(self):
        body = dict(self.bodies["warning"])
        del body["warnings"]
        self.assertEqual(self.pings(body), [])
        self.assertEqual(self.pings({"link_tags": {"status": "ok"}, "status": "ok"}), [])  # status not first


# =========================================================================== small items
class SmallItems(Exact, r4.Base):

    def test_capacity_allows_the_same_60_s_ahead_as_fresh_capture(self):
        ids = r10.adopted_ids(self.baseline)  # round 12: the plan-pinned (adopted) ids
        self.history(*r10.SITTING_STEPS, facts={"new-resources": ids})
        plan, _ = r10.TwoSittings.admission_plan(self, ids)
        d = r10.TwoSittings.adm_dir(self)
        self.call("init", "--sitting1", str(self.run), run=d, plan=plan)
        chain_pass(d, plan, "baseline", "decisions")
        stores = {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "capacity", run=d, plan=plan)
            self.assertExact("CAPACITY_FRESH_MEASUREMENT_REQUIRED", self.call, "close", "capacity", "--result", "PASS",
                             "--evidence", self.ev({"measured_at": at(90), "stores": stores}), run=d, plan=plan)
            self.assertEqual(self.call("close", "capacity", "--result", "PASS", "--evidence",
                                       self.ev({"measured_at": at(20), "stores": stores}), run=d, plan=plan), 0)

    def test_positive_control_capacity_report_alone_allows_no_skew(self):
        """Positive control (holds on 5fde0065 too): the command on its own still refuses a future measurement."""
        now = dt.datetime.now(U)
        obs = {"measured_at": (now + dt.timedelta(seconds=20)).isoformat(),
               "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
        with self.assertRaises(ValueError):
            capacity_report.report(obs, now)

    def test_canonical_instant_pads_the_year(self):
        for value, want in (("0026-12-21T10:00:00Z", "0026-12-21T10:00:00.000000Z"),
                            ("0999-01-02T03:04:05.5+00:00", "0999-01-02T03:04:05.500000Z")):
            with self.subTest(value):
                got = sr.canonical_instant(value)
                self.assertEqual(got, want)
                self.assertIsNotNone(sr.ISO_INSTANT.fullmatch(got))

    def test_year_typo_in_guard_freshness_is_a_plain_refusal(self):
        with self.assertRaises(sr.Refused) as cm:
            sr.fresh_capture("0026-12-21T10:00:00Z", None, dt.datetime.now(U), "GUARD")
        self.assertEqual(str(cm.exception), "GUARD_NOT_FRESH")

    def test_escaped_guard_key_names_the_key(self):
        data = b'{"compliance\\u005fdeployments": 3, "x": NaN}'
        self.assertEqual(sr._guard_fatal_text(data.decode()), (None, True))
        self.assertTrue(sr.guard_key_named('{"railway\\u005Fconfig\\u005fapply\\u005fused": 1}'))
        self.assertTrue(sr.guard_key_named('{"\\u0073topped_at": 1}'))

    def test_positive_control_unrelated_text_names_no_guard_key(self):
        """Positive control (holds on 5fde0065 too)."""
        self.assertIsNone(sr.guard_fatal_scan(b'{"note": "x\\u005fy", "n": NaN}'))

    def test_decision_ids_are_capped(self):
        long_ = "D16-status-resolved-founder-approved-admission-unblocked"
        for i in (long_, "D01-" + "a" * 37, "D01-a-b-c-d-e-f"):
            with self.subTest(i):
                self.assertExact("DECISIONS_ID:\"" + i + "\":NOT_OUR_WORDS", fp.check_decision_ids, [{"id": i}])
        fp.check_decision_ids([{"id": "D01-" + "a" * 36}, {"id": "D01-a-b-c-d-e"}])

    def test_positive_control_live_ids_pass(self):
        """Positive control (holds on 5fde0065 too)."""
        fp.check_decision_ids(live()["decisions"])


# =========================================================================== 3. rt-mutagen #11 survivors
class MutagenRT11(Admission):
    """Each test pins behaviour 5fde0065 already had; it fails with the named rt-mutagen #11 mutant applied."""

    def test_M13_admission_steps_in_order(self):
        self.bound()
        for name in ("decisions", "capacity", "admission"):
            with self.subTest(name):
                self.assertExact("PREVIOUS_STEP_NOT_PASS", self.adm, self.d, self.adm_plan, "begin", name)
        chain_pass(self.d, self.adm_plan, "baseline")
        self.assertExact("PREVIOUS_STEP_NOT_PASS", self.adm, self.d, self.adm_plan, "begin", "capacity")
        self.assertExact("PREVIOUS_STEP_NOT_PASS", self.adm, self.d, self.adm_plan, "begin", "admission")

    def test_M25_one_new_service_id_differs_volumes_unchanged(self):
        ids = self.complete_sitting1()
        other = copy.deepcopy(ids)
        no_volume = sorted(set(other["services"]) - set(other["volumes"]))[0]
        other["services"][no_volume] = str(uuid.uuid4())
        plan, _ = self.admission_plan(other)
        self.assertExact("SITTING1_TARGET_MISMATCH", self.init_adm, plan, self.adm_dir(), self.run)

    def test_M08_admission_freeze_accepts_owner_start_command(self):
        post = r10.post_sitting_baseline(self.baseline, new_ids())
        for s in post["services"]:
            if s["service"]["name"] in fp.OWNERS:
                s["config"]["deploy"] = {"startCommand": "python3 -m app"}
        self.assertEqual(fp.freeze(json.dumps(post), kind="admission", sitting1=rs.own_sitting1(json.dumps(post)))["kind"], "admission")

    def test_M14_plan_without_a_known_kind_refuses_frozen_plan(self):
        for kind in (None, "other"):
            with self.subTest(kind):
                frozen = copy.deepcopy(self.frozen)
                if kind is None:
                    del frozen["kind"]
                else:
                    frozen["kind"] = kind
                p = self.root / ("plan-%s.json" % uuid.uuid4().hex[:8])
                p.write_text(json.dumps(frozen))
                self.assertExact("FROZEN_PLAN", sr.load_plan, p)

    def test_M40_no_sitting1_complete_on_an_intermediate_close(self):
        self.begin_open("baseline")
        self.out.truncate(0)
        self.out.seek(0)
        self.assertEqual(self.close("baseline", dict(self.baseline, captured_at=now_canonical())), 0)
        last = json.loads(self.out.getvalue().strip().splitlines()[-1])
        self.assertEqual(last["status"], "PASS")
        self.assertNotIn("run", last)
        self.assertNotIn("next", last)

    def test_M18_record_of_a_step_not_in_the_run_kind_refuses(self):
        chain_pass(self.run, self.plan, "baseline")
        run = sr.open_run(self.run, self.plan)[0]
        # Round 18b: the writer refuses it too; to forge a validly MACed and chained one the step is allowed while writing.
        self.assertExact("RECORD_SCHEMA", run.append, "admission", "UNKNOWN")
        with patch.dict(sr.KIND_STEPS, sitting=(*sr.KIND_STEPS["sitting"], "admission")):
            run.append("admission", "UNKNOWN")
        self.assertExact("RECORD_SCHEMA", sr.load_chain, self.run, *sr.load_manifest(self.run))


if __name__ == "__main__":
    unittest.main()
