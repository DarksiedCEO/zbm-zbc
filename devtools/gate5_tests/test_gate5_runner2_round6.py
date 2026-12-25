"""Gate 5 sitting runner, round 6 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #5 of 176174d8.

Red team #5 (AEGIS run runner5-176174d-20261221T185117Z). Each class names the finding or brief item it covers.
Threat model (Andre, 2026-12-21 12:44 PT): his macOS account is trusted; honest mistakes, crashes, outages, bad
provider data, the operator's own STOP file and plain bugs are in scope. Offline and synthetic only.
"""

import contextlib
import datetime as real_dt
import errno
import fcntl
import json
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import merge_fixture, stop_marker  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from table_pins import K  # noqa: E402

U = real_dt.timezone.utc


def drop_stop_on(run_dir, status):
    """An os.link wrapper that drops the operator's plain STOP file while the record with `status` is written
    (after the STOP checks, before the link): the instant rt-splitsecond raced. Round 20: the bytes are written before the
    checks now, so the instant is the link."""
    real = os.link

    def link(a, b, *more, **kw):
        if ('"status":"%s"' % status).encode() in Path(a).read_bytes() and not (run_dir / "STOP").exists():
            (run_dir / "STOP").write_text("{}")
        return real(a, b, *more, **kw)
    return rs.disk(link=link)


# =========================================================================== A2. STOP through one function
class StopOrdering(r4.Base):
    """rt-splitsecond toctou-window:1166 (high) and :1210; rt-blackout failure-unhandled:2029 (high)."""

    def test_stop_file_during_begin_record_exits_non_zero(self):
        self.history(*before("routing"))
        with drop_stop_on(self.run, "UNKNOWN"), patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "routing")
        self.assertIsInstance(r, sr.Refused)
        self.assertNotIn("perform actions", self.out.getvalue())
        self.assertTrue(self.stopped())
        self.assertEqual(self.status_of("routing"), "FAIL")
        m = json.loads((self.run / "manifest.json").read_text())
        self.assertEqual(self.ks.get_stop(m["run_id"]), "STOP")  # key-store latch written

    def test_stop_file_during_close_pass_exits_non_zero(self):
        self.begin_open("owner-limits")
        with drop_stop_on(self.run, "PASS"):
            r = self.try_call("close", "owner-limits", "--result", "PASS", "--evidence",
                              self.ev(T.staged("owner-limits")))
        self.assertIsInstance(r, sr.Refused)
        self.assertNotIn('"status": "PASS"', self.out.getvalue())
        self.assertTrue(self.stopped())

    def test_a_stop_that_arrives_with_the_bytes_leaves_no_record(self):
        """Round 20: the bytes are on disk before the last look, so this STOP is seen before the record is linked: the begin or the
        PASS never happened; a begun step is FAIL as ever."""
        for status, before_it, after in (("UNKNOWN", None, None), ("PASS", "UNKNOWN", "FAIL")):
            with self.subTest(status):
                __import__("runner2_support").restart(self)
                if before_it:
                    self.begin_open("owner-limits")
                else:
                    self.history(*before("owner-limits"))
                real = sr._tmp_with

                def tmp_with(d, data, *prefix, status=status, real=real):
                    if ('"status":"%s"' % status).encode() in data:
                        (self.run / "STOP").write_text("{}")
                    return real(d, data, *prefix)
                with patch.object(sr, "_tmp_with", tmp_with), patch.object(sr, "open_blockers", lambda n: []):
                    r = self.try_call("begin", "owner-limits") if before_it is None else self.try_call(
                        "close", "owner-limits", "--result", "PASS", "--evidence", self.ev(T.staged("owner-limits")))
                self.assertEqual((str(r), self.status_of("owner-limits"), self.stopped()), ("RUN_STOPPED", after, True))
                self.assertNotIn('"status": "PASS"' if before_it else "perform actions", self.out.getvalue())

    def test_stop_file_during_writer_begin_never_launches(self):
        launches = []
        with drop_stop_on(self.run, "UNKNOWN"):
            try:
                r = self.writer_begin(launches)
            except sr.Refused as e:
                r = e
        self.assertEqual(launches, [])
        self.assertIsInstance(r, sr.Refused)
        self.assertTrue(self.stopped())

    def test_the_local_file_is_written_before_the_latch_and_the_record(self):
        self.begin_open("baseline")
        order = []
        real_latch, real_file = self.ks.set_stop, sr.write_stop
        self.ks.set_stop = lambda run_id: (order.append("latch"), real_latch(run_id))[1]
        with patch.object(sr, "write_stop", lambda *a: (order.append("file"), real_file(*a))[1]):
            self.close("baseline", result="FAIL")
        self.assertEqual(order[:2], ["file", "latch"])  # round 18: local first, never behind the key store
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_latch_alone_stops_the_run(self):
        self.begin_open("baseline")
        m = json.loads((self.run / "manifest.json").read_text())
        self.ks.set_stop(m["run_id"])  # e.g. a crash right after the latch, before the file and the record
        self.assertTrue(self.stopped())
        r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIn("RUN_STOPPED", str(r))
        # Round 17: the refused close itself completed the stop (STOP record, FAIL); nothing is left for `stop`.
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)  # round 23 (N4)

    @rs.types_the_phrase()
    def test_a_guard_whose_doubt_cannot_be_recorded(self):
        """Round 25 (the guard rule): what the guard says is recorded before it is asked. Where the disk takes nothing, nothing is asked and nothing begun or ended; `stop` stops the run even then."""
        self.history(*before("secret-commit"))
        g = {**T.guard(), "railway_config_apply_used": True}
        evf = self.ev(g)
        run_dir, real_open = str(self.run), os.open

        def ro_open(path, flags, *a, **k):
            if os.path.dirname(str(path)) == run_dir and flags & os.O_CREAT:
                raise OSError(errno.EROFS, "read-only", str(path))
            return real_open(path, flags, *a, **k)

        def refuse(*a):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        self.ks.faults = ["fail"] * 50
        with patch.object(self.ks, "set_stop", refuse), rs.disk(open=ro_open), \
                patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", evf)
            self.assertIn("NOT_DONE:OSError", str(r))
            self.assertEqual((stop_marker(self.root, self.run).exists(), self.status_of("secret-commit")), (False, None))
            with self.assertRaisesRegex(sr.Refused, "^STEP_FAILED_STOPPED:"):  # stopped; the records are for a later `stop`
                sr.main(["stop", "--run", str(self.run)])
        self.ks.faults = []
        self.assertTrue(stop_marker(self.root, self.run).exists())
        self.assertTrue(self.stopped())
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(T.guard()))
        self.assertIn("RUN_STOPPED", str(r))


# =========================================================================== A1. registry wedge and lock
class RegistryWedgeAndLock(r4.Base):
    """rt-blackout partial-write-left:1300 (first claim) and timeout-missing:1272 (registry lock)."""

    def test_first_claim_without_anchor_does_not_wedge(self):
        self.begin_open("baseline")
        real = self.ks.set_registry
        calls = []

        def refuse_once(rid, value):
            calls.append(value)
            if len(calls) == 1:
                raise sr.Refused("KEYSTORE_WRITE_FAILED")
            return real(rid, value)

        self.ks.set_registry = refuse_once
        # Round 20: the claim comes before the commit: a plain refusal, nothing recorded; the registry is not wedged.
        r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIsNone(self.ks.get_registry(sr.registry_id()))
        self.assertEqual((str(r), self.status_of("baseline"), self.stopped()), ("KEYSTORE_WRITE_FAILED", "UNKNOWN", False))
        self.assertEqual(len([e for e in os.listdir(self.root / K.sitting_runner.REGISTRY_NAME) if not e.startswith(".")]), 1)
        run2 = self.root / "run2"
        run2.mkdir(mode=0o700)
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline", run=run2)
            other = dict(self.baseline, captured_at=real_dt.datetime.now(U).isoformat())  # R10-Q1: after begin
            self.assertEqual(self.close("baseline", other, run=run2), 0)  # not wedged
        self.assertEqual(self.close("baseline", self.baseline), 0)  # and the first run's own step goes on

    def test_stop_works_whatever_the_registry_state(self):
        self.begin_open("baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        self.ks.registry.clear()  # anchor gone while one marker stays: a broken registry for repair_claims
        (self.root / sr.REGISTRY_NAME / ("f" * 64)).write_text("{}")
        (self.run / "STOP").write_text("{}")
        with contextlib.redirect_stdout(self.out):
            sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
        self.assertTrue(any(r["status"] == "STOP" for r in sr.load_chain(self.run, *sr.load_manifest(self.run))))

    def test_registry_lock_waits_a_bounded_time(self):
        self.begin_open("baseline")
        reg = self.root / sr.REGISTRY_NAME
        reg.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(reg, os.O_RDONLY | os.O_DIRECTORY)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            t0 = time.monotonic()
            with patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.3, create=True):
                r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
            self.assertLess(time.monotonic() - t0, 10)
            self.assertIn("EVIDENCE_REGISTRY_BUSY", str(r))
        finally:
            os.close(fd)
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")  # a clean refusal: the step stays open


# =========================================================================== A3. guard evidence strict
class GuardEvidenceStrict(r4.Base):
    """rt-gremlin crash-on-input:1922 (high) and validation-inconsistent:1917."""

    def given(self, step, ev, code, stopped):
        self.history(*before(step))
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", step, "--evidence", self.ev(ev))
        self.assertIsInstance(r, sr.Refused)
        self.assertEqual(str(r), code)
        self.assertEqual(self.stopped(), stopped)

    WRONG = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"  # round 22 (Q-b): plain

    @rs.types_the_phrase()
    def test_unhashable_status_before_a_fatal_row_is_fatal(self):
        g = T.guard()
        g["compliance_deployments"] = [{"stopped_at": "config.load", "deployment_status": ["CRASHED"]},
                                       {"stopped_at": "api.listen", "deployment_status": "SUCCESS"}]
        self.given("secret-commit", g, "COMPLIANCE_STARTED_PAST_CONFIG_LOAD", True)

    @rs.types_the_phrase()
    def test_config_apply_values_that_are_no_boolean(self):
        """One that says yes ends the run; one that says no, or nothing, is corrected (Q-b)."""
        for i, v in enumerate((1, "true", "yes", 0, None)):
            with self.subTest(v=v):
                self.run = self.root / ("run-t%d" % i)
                self.run.mkdir(mode=0o700)
                self.given("secret-commit", {**T.guard(), "railway_config_apply_used": v}, "RAILWAY_CONFIG_APPLY_USED" if v else self.WRONG, bool(v))

    def test_commission_guard_type_failure_is_refused(self):
        self.given("compliance-commission", {**T.commission_guard(), "unrelated_staged_changes": False}, self.WRONG, False)


# =========================================================================== A4. merge proof
class MergeProofPinned(r4.Base):
    """rt-counterfeit vacuous-success-condition:1759 (high); rt-revenant stale-state-accepted:1759."""

    def setUp(self):
        super().setUp()
        self.repo, self.base_c, self.reviewed, self.squash, self.other = merge_fixture()

    def ev(self, **kw):
        return {"services": T.readback(), "result": "PASS", "checked": __import__("runner2_support").named_checks("merge"),
                "main_merge_commit": self.squash, "reviewed_head_commit": self.reviewed, **kw}

    def verify(self, ev, frozen=None):
        if not getattr(self, "_merge_begun", False):  # round 7: history once, then merge begun (readback after it)
            self.history(*before("merge"))
            from runner2_support import chain_begin
            chain_begin(self.run, self.plan, "merge")
            self._merge_begun = True
        return sr.verify("production_readback", ev, self.run, frozen or self.frozen)

    def test_good_squash(self):
        self.assertIn("first-parent", self.verify(self.ev()))

    def test_lane_head_as_merge_commit_refuses(self):
        self.assertRefused("MERGE_COMMIT_IS_REVIEWED_HEAD", self.verify, self.ev(main_merge_commit=self.reviewed))

    def test_reviewed_head_must_be_the_pinned_one(self):
        self.assertRefused("MERGE_REVIEWED_HEAD_NOT_PLAN", self.verify, self.ev(reviewed_head_commit=self.base_c))
        unpinned = fp.freeze(json.dumps(self.baseline))
        self.assertRefused("MERGE_REVIEWED_HEAD_NOT_PINNED", self.verify, self.ev(), unpinned)

    def test_main_not_fetched_refuses(self):
        with patch.object(sr, "MAIN_REF", "refs/remotes/origin/main"):
            self.assertRefused("MERGE_COMMIT_UNVERIFIABLE", self.verify, self.ev())

    def test_later_main_commit_is_not_the_merge(self):
        self.assertRefused("MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD", self.verify, self.ev(main_merge_commit=self.other))

    def test_freeze_checks_the_reviewed_head(self):
        with self.assertRaisesRegex(fp.Refused, "REVIEWED_HEAD_COMMIT"):
            fp.freeze(json.dumps(self.baseline), "abc")
        self.assertEqual(fp.freeze(json.dumps(self.baseline), self.reviewed)["reviewed_head_commit"], self.reviewed)

    def assertRefused(self, code, fn, *a, **k):
        with self.assertRaises(sr.Refused) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))


# =========================================================================== A5 (part). writer without state
class WriterStateAbsent(r4.Base):
    """rt-counterfeit evidence-forgeable:2262 (high), honest part: the runner died after the UNKNOWN record and
    before the writer; a manual close PASS with no writer-state at all is FAIL + STOP, never PASS or left open."""

    def test_manual_close_without_writer_state_refuses(self):
        """Round 22 (L14): it was FAIL + STOP; a file that is not there is no verdict. Never PASS, the step stays open, FAIL is the operator's own word."""
        run = self.history(*before("secret-provision"))
        (self.run / "writer-state.json").unlink(missing_ok=True)
        run.append("secret-provision", "UNKNOWN")  # the crash point: committed, no writer launched
        r = self.try_call("close", "secret-provision", "--result", "PASS")
        self.assertEqual(str(r), "WRITER_STATE_MISSING")
        self.assertEqual((self.status_of("secret-provision"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        self.assertIn("cannot tell whether the writer was released", sr.status(self.run)["open_step"]["next"])
        self.try_call("close", "secret-provision", "--result", "FAIL")
        self.assertEqual(self.status_of("secret-provision"), "FAIL")
        self.assertTrue(self.stopped())


# =========================================================================== A6. baseline closed
class BaselineClosed(unittest.TestCase):
    """rt-inquisitor claim-falsified checklist:486/489; rt-gremlin malformed-input-accepted freeze_plan:182."""

    def setUp(self):
        self.b = T.baseline()

    def refuses(self, code):
        with self.assertRaisesRegex(fp.Refused, code):
            fp.freeze(json.dumps(self.b))

    def test_values_in_provider_objects_refuse(self):
        for k in ("latestDeployment", "tracing", "environment"):
            with self.subTest(k=k):
                self.b = T.baseline()
                self.b["services"][0][k] = {"variables": {"DATABASE_URL": "plain"}}
                # round 16: latestDeployment is null or exactly {id, at}: any other object is a named value refusal
                self.refuses("BASELINE_VALUE:latestDeployment" if k == "latestDeployment" else "BASELINE_UNKNOWN_KEY")
        self.b = T.baseline()
        self.b["services"][0]["config"]["build"] = {"variables": {"A": "b"}}  # round 16: build keys are documented ones
        self.refuses("BASELINE_UNKNOWN_KEY")
        self.b = T.baseline()
        self.b["services"][0]["config"]["deploy"] = {"variables": {"A": "b"}}
        self.refuses("BASELINE_UNKNOWN_KEY")

    def test_used_deploy_keys_still_pass(self):
        self.b["services"][0]["config"]["deploy"] = {"restartPolicyType": "ON_FAILURE"}
        self.assertTrue(fp.freeze(json.dumps(self.b)))

    def test_variable_names_follow_the_grammar(self):
        for bad in ("DB_PASSWORD=plain", "not a name at all", "lower"):
            with self.subTest(bad=bad):
                self.b = T.baseline()
                self.b["services"][0]["variableNames"].append(bad)
                self.refuses("BASELINE_VARIABLE_NAME")

    def test_identity_normalises_timestamps_by_value(self):
        a = {"x": {"when": "2026-12-21T18:00:00Z"}}
        b = {"x": {"when": "2026-12-21T10:00:00-08:00"}}
        c = {"x": {"when": "2026-12-21T18:00:00+00:00"}}
        self.assertEqual(sr.evidence_identity(a), sr.evidence_identity(b))
        self.assertEqual(sr.evidence_identity(a), sr.evidence_identity(c))
        self.assertNotEqual(sr.evidence_identity(a), sr.evidence_identity({"x": {"when": "2026-12-21T18:00:01Z"}}))


# =========================================================================== B1. first due at control-activation
class FirstDueAtControlActivation(r4.Base):
    """rt-nemesis unowned-surface:1574 (high): the observer arms the first due at control-activation."""

    def scenario(self, minutes_ahead):
        due = int(real_dt.datetime.now(U).timestamp()) + minutes_ahead * 60
        self.history(*before("control-activation"), facts={"closed-configuration": {"first_due_utc_seconds": due}})
        with patch.object(sr, "open_blockers", lambda n: []):
            return self.try_call("begin", "control-activation")

    def test_past_first_due_refuses_begin(self):
        self.assertIn("FIRST_DUE_IN_PAST", str(self.scenario(-120)))

    def test_first_due_inside_the_margin_refuses_begin(self):
        self.assertIn("FIRST_DUE_TOO_SOON", str(self.scenario(30)))

    def test_close_rechecks(self):
        self.assertEqual(self.scenario(90), 0)
        later = real_dt.datetime.now(U) + real_dt.timedelta(minutes=45)
        ev = {**T.staged("control-activation"), **T.control_ok()}
        with self.assertRaisesRegex(sr.Refused, "FIRST_DUE_TOO_SOON"):
            sr.verify("staged", ev, self.run, self.frozen, step="control-activation", now=later)


# =========================================================================== B2. URL credentials, linear
class UrlCredentialLinear(r4.Base):
    """rt-siphon redos:60 (high); rt-gremlin and rt-inquisitor URL credential forms."""

    def test_credential_forms_refuse(self):
        for s in ("redis://:pw0rd@host:6379", "https://tok3n@host/x", "postgres://u:p@h/db", "x amqp://a@b"):
            with self.subTest(s=s):
                self.assertRefused("EVIDENCE_MAY_CONTAIN_SECRET", sr.load_evidence, self.ev({"note": s}))
        for s in ("https://host/path@x", "mailto:a@b.example", "see a://b and c@d", "https://host:443/"):
            with self.subTest(s=s):
                sr.load_evidence(self.ev({"note": s}))

    def test_linear_up_to_the_cap(self):
        """Round 21: judged by the growth of this process's own CPU time (8 times the text: 8 times the work when linear, 64 when
        quadratic), never by a clock on the wall, which a busy machine moves."""
        n = sr.EVIDENCE_LIMIT - 20

        def work(unit, size):
            s = (unit * (size // len(unit) + 1))[:size]
            took = []
            for _ in range(5):
                t0 = time.process_time()
                sr.url_credential(s)
                sr.secretish(s)
                took.append(time.process_time() - t0)
            return min(took)
        for unit in ("a", "a.", "://", "a://b"):
            self.assertLess((work(unit, n) - 0.005) / work(unit, n // 8), 24, unit)


# =========================================================================== B3/B4/B7. decisions
class Decisions(unittest.TestCase):
    """rt-nemesis business-logic-abuse:1423; rt-counterfeit fail-open-check freeze_plan:131; rt-inquisitor and
    rt-puppeteer founder quote; rt-gremlin approval date."""

    def rows(self):
        return json.loads((GATE5 / "open_decisions.json").read_text())

    def test_step_names_match_the_runner(self):
        self.assertEqual(fp.STEP_NAMES, tuple(s["name"] for s in K.sitting_runner.STEPS))

    def test_blocks_must_name_steps(self):
        d = self.rows()
        d["decisions"].append({"id": "DX", "status": "DEFERRED", "blocks": ["shedule-activation"]})
        with self.assertRaisesRegex(fp.Refused, "DECISIONS_BLOCKS_NOT_A_STEP"):
            fp.check_decisions(d)

    def test_exact_step_names_block(self):
        d = self.rows()
        d["decisions"].append({"id": "DX", "status": "FOUNDER_CONFIRMATION_REQUIRED", "blocks": ["owner-activation:seo"]})
        rows = fp.check_decisions(d)
        with patch.object(sr, "decisions", lambda: rows):
            self.assertIn("DX", sr.open_blockers("owner-activation:seo"))
            self.assertNotIn("DX", sr.open_blockers("owner-activation:ledger"))

    def test_old_style_approval_refuses(self):
        """Round 9: no approval form in the file counts any more (typed at the sitting); the round-5..8 fields refuse
        as unknown row keys (closed row schema)."""
        for form in ([{"date": "2026-12-21T10:45-08:00", "quote": "I give the thumbs up today.", "source": "x"}],
                     [{"ledger_id": "FA-20261221-1045-1"}]):
            d = self.rows()
            for r in d["decisions"]:
                if r["status"] == "RESOLVED":
                    r["founder_approval"] = form
            with self.assertRaisesRegex(fp.Refused, "^DECISIONS_SCHEMA$"):
                fp.check_decisions(d)

    # Round 6b: compliance_commission.py is back to its f5fa44b6 bytes (the image runs those), so the round-6
    # allow_abbrev change and its test are withdrawn; see NOTES (needs a new image to come back).


# =========================================================================== B5/B6. mutation survivors (rt-mutagen #5)
class MutagenR5(r4.Base):
    """m26 ledger-switch exact set; m50 registry conflict; m46 head moved before writer; m45 stop marker during the
    settle window; m05 baseline PASS in the future."""

    def test_m26_ledger_switch_foreign_name_refuses(self):
        self.history(*before("ledger-switch"))
        __import__("runner2_support").chain_begin(self.run, self.plan, "ledger-switch")
        ev = {**T.staged("ledger-switch"), "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": sorted(T.compliance_names()) + ["FOREIGN_NAME"]}
        self.assertRefused("LEDGER_SWITCH_COMPLIANCE_NAMES", sr.verify, "ledger_switch", ev, self.run, self.frozen)
        ev["compliance_variable_names"] = sorted(T.compliance_names())
        self.assertTrue(sr.verify("ledger_switch", ev, self.run, self.frozen))

    def test_m50_evidence_claimed_by_another_run_refuses_at_open(self):
        self.begin_open("baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        reg = self.root / sr.REGISTRY_NAME
        (marker,) = [p for p in reg.iterdir()]
        mk = json.loads(marker.read_text())
        mk["run_id"] = "00000000-0000-4000-8000-000000000000"
        marker.write_text(json.dumps(mk))
        with self.assertRaisesRegex(sr.Refused, "EVIDENCE_REGISTRY_CONFLICT"):
            sr.open_run(self.run, self.plan)

    def guard_run(self):
        self.history(*before("secret-provision"))
        run, _, _, _ = sr.open_run(self.run, self.plan)
        run.append("secret-provision", "UNKNOWN")
        return run

    def test_m46_head_moved_before_writer_refuses(self):
        run = self.guard_run()
        self.ks.heads[run.m["run_id"]] = sr.head_value(1, "0" * 64, "PASS")
        with patch.object(sr, "WRITER_SETTLE_SECONDS", 0):
            self.assertRefused("CHAIN_HEAD_MOVED_BEFORE_WRITER", sr.launch_guard, run)

    def test_m45_stop_marker_in_the_settle_window_refuses(self):
        run = self.guard_run()
        self.assertTrue(sr.stop_sighted(self.run, "test", decided="STOP_COMMAND").durable)
        with patch.object(sr, "WRITER_SETTLE_SECONDS", 0):
            self.assertRefused("RUN_STOPPED_BEFORE_WRITER", sr.launch_guard, run)

    def test_m05_baseline_pass_in_the_future_is_stale(self):
        run = self.history(*before("closed-configuration"))
        past = real_dt.datetime.now(U) - real_dt.timedelta(hours=1)

        class Clock(real_dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return past if tz is None else past.astimezone(tz)

        shim = types.SimpleNamespace(datetime=Clock, timedelta=real_dt.timedelta, timezone=real_dt.timezone)
        with patch.object(sr, "dt", shim):
            self.assertRefused("CLOCK_IS_BEHIND_THE_LAST_RECORD", sr.baseline_fresh, run)  # round 20: says what is wrong

    def assertRefused(self, code, fn, *a, **k):
        with self.assertRaises(sr.Refused) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))


class OneTimeLatch(r4.Base):
    """R6-Q1 (A1): rt-revenant replay-accepted:55 (high): the writer relaunched by a new run (other HOME)."""

    def test_second_writer_begin_in_another_run_refuses(self):
        launches = []
        self.writer_begin(launches)
        self.assertEqual(len(launches), 1)
        self.run = self.root / "run-b"
        self.run.mkdir(mode=0o700)
        self.ks.registry.clear()
        import shutil
        shutil.rmtree(self.root / sr.REGISTRY_NAME)  # e.g. another HOME: a fresh registry; the latch still holds
        r = None
        try:
            r = self.writer_begin(launches)
        except sr.Refused as e:
            r = e
        self.assertIn("ONE_TIME_STEP_ALREADY_STARTED", str(r))
        self.assertEqual(len(launches), 1)
        self.assertFalse(self.stopped())  # refused before anything was begun

    def test_latch_write_failure_begins_nothing_and_can_be_tried_again(self):
        launches = []

        def refuse(lid, value):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")
        with patch.object(self.ks, "create_onetime", refuse, create=True):
            try:
                self.writer_begin(launches)
            except sr.Refused:
                pass
        self.assertEqual(launches, [])
        self.assertIsNone(self.status_of("secret-provision"))  # round 18: the latch comes before the record
        self.assertFalse(self.stopped())


if __name__ == "__main__":
    unittest.main()
