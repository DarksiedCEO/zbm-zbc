"""Gate 5 sitting runner, round 8 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #8 of 246926d0.

Red team #8 (AEGIS run runner8-246926d-20261222T000858Z). Threat model as in round 6: Andre's account is trusted;
honest mistakes, crashes, outages, bad provider data, the operator's own STOP and plain bugs are in scope.

Claims, worded exactly: the tests in this file fail on 246926d0 (the input is accepted there, the check or the
argument does not exist there, or the outcome differs), EXCEPT the tests whose names start with
`test_positive_control_`: those pass on 246926d0 too and only pin behaviour that must keep working (no regression
proof). The per-test result on 246926d0 is in /home/claude/notes/gate5-runner2/r8/round8-tests-on-246926d0.log.
Round 9: the FounderLedger tests were removed with the founder ledger (REDESIGN C: the founder types each RESOLVED
decision's fingerprint at the sitting; see test_gate5_runner2_round9.py), and ReadbackPerService expectations follow
the round-9 cross-service rule. Offline and synthetic only: no Railway, no network, no keychain (the in-memory key
store is injected).
"""

import contextlib
import datetime as real_dt
import errno
import fcntl
import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import provision_operator as po  # noqa: E402
import report_delivery as rd  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from runner2_support import authorized, binding_for, captured_at, deployment_id  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_sitting_runner import synthetic_baseline  # noqa: E402
from table_pins import K  # noqa: E402

U = real_dt.timezone.utc
REAL_CONFIRM = sr.confirm  # saved before any test patches it

class Exact:
    def assertExact(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused, po.Refused, rd.Refused)) as cm:
            fn(*a, **k)
        self.assertEqual(str(cm.exception), code)

    def assertRefusedIn(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused)) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))
        return str(cm.exception)


# (A. founder approval ledger: removed in round 9 with the ledger itself.)
# =========================================================================== B. production readback per service
class ReadbackPerService(Exact, r4.Base):
    """rt-revenant stale-state-accepted:2155 (high), rt-counterfeit vacuous-success-condition:2155 (high), :2190 and
    :1814, rt-revenant :2148: every service a step redeploys must show a deployment id never recorded for it before;
    ids are distinct across services; routing's Ledger row is fresh and new too."""

    THREE = ("detection", "orchestrator", "stripe-gateway")

    def secret_commit_ev(self, services):
        # the writer staged compliance, ledger and orchestrator (T.WRITER_NAMES): ledger and orchestrator redeploy
        return {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": T.WRITER_NAMES,
                "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": services}

    def merged(self):
        self.begin_open("merge")
        rows = T.readback()
        self.assertEqual(self.close("merge", T.merge_evidence(rows)), 0)
        return rows

    def to_secret_commit(self):
        self.history("new-resources", "closed-configuration", "secret-provision")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "secret-commit", "--evidence", self.ev(T.guard()))

    def to_routing(self):
        self.history("new-resources", "closed-configuration", "secret-provision", "secret-commit",
                     "compliance-commission", "ledger-switch")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "routing")

    def again(self, row):
        return {**row, "captured_at": captured_at(1)}

    def test_routing_partial_redeploy_refuses(self):
        rows = self.merged()
        self.to_routing()
        three = T.readback(self.THREE, new=self.THREE)
        three["detection"] = self.again(rows["detection"])  # only detection kept its merge deployment
        ev = {**T.staged("routing"), "services": {**three, "ledger": T.ledger_row()}}
        self.assertExact("READBACK_REPLAYED:detection:merge", self.close, "routing", ev)
        ledger_again = T.ledger_row(deployment_id=rows["ledger"]["deployment_id"],
                                    deployment_created_at=rows["ledger"]["deployment_created_at"])  # Ledger not redeployed either
        ev = {**T.staged("routing"), "services": {**T.readback(self.THREE, new=self.THREE), "ledger": ledger_again}}
        self.assertExact("READBACK_REPLAYED:ledger:merge", self.close, "routing", ev)
        self.assertEqual(self.status_of("routing"), "UNKNOWN")

    def test_routing_ledger_row_is_fresh_and_identified(self):
        self.merged()
        self.to_routing()
        for bad, code in (({"source": "image", "image_sha256": T.LEDGER_OWNER_SHA}, "READBACK_LEDGER_NOT_OWNER_IMAGE"),
                          (T.ledger_row(captured_at=captured_at(-3600), deployment_created_at=captured_at(-3601)), "DEPLOYMENT_NOT_AFTER_BEGIN:ledger"),
                          (T.ledger_row(deployment_id="not-a-uuid"), "READBACK_DEPLOYMENT_ID:ledger")):
            with self.subTest(code):
                ev = {**T.staged("routing"), "services": {**T.readback(self.THREE, new=self.THREE), "ledger": bad}}
                self.assertExact(code, self.close, "routing", ev)
        ev = {**T.staged("routing"), "services": {**T.readback(self.THREE, new=self.THREE), "ledger": T.ledger_row()}}
        self.assertEqual(self.close("routing", ev), 0)
        self.assertIn("ledger", sr.chain_facts(sr.load_chain(self.run, *sr.load_manifest(self.run)), "routing")
                      ["readback_deployments"])

    def test_secret_commit_staged_service_not_redeployed_refuses(self):
        rows = self.merged()
        self.to_secret_commit()
        new = T.readback(new=("ledger",))
        new["ledger"] = self.again(rows["ledger"])  # staged (writer names on it), kept merge's id
        self.assertExact("READBACK_REPLAYED:ledger:secret-commit", self.close, "secret-commit", self.secret_commit_ev(new))
        self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")

    def test_positive_control_unstaged_service_may_keep_its_id(self):
        """Positive control (passes on 246926d0 too): detection and stripe-gateway are not in secret-commit's staged
        set, so they may keep merge's ids; the staged ones are new. Pins that the rule is per service, not any-row
        (kills rt-mutagen M34's over-refusal direction)."""
        rows = self.merged()
        self.to_secret_commit()
        new = T.readback(new=("ledger",))
        for n in ("detection", "stripe-gateway"):
            new[n] = self.again(rows[n])
        self.assertEqual(self.close("secret-commit", self.secret_commit_ev(new)), 0)

    def test_secret_commit_note_names_only_checked_services(self):
        self.merged()
        self.to_secret_commit()
        self.assertEqual(self.close("secret-commit", self.secret_commit_ev(T.readback(new=("ledger",)))), 0)
        rec = sr.chain_record(sr.load_chain(self.run, *sr.load_manifest(self.run)), "secret-commit", "PASS")
        self.assertIn("deployed after this step began: ledger; not required to redeploy: detection,orchestrator,stripe-gateway;", rec["note"])
        self.assertNotIn("new deployments)", rec["note"])

    def test_one_id_for_several_services_refuses(self):
        self.begin_open("merge")
        rows = T.readback()
        for n in rows:
            rows[n]["deployment_id"] = rows["ledger"]["deployment_id"]
        self.assertExact("READBACK_DEPLOYMENT_IDS_NOT_DISTINCT", self.close, "merge", T.merge_evidence(rows))
        self.assertEqual(self.status_of("merge"), "UNKNOWN")


# =========================================================================== 1. unpinned plan
class UnpinnedPlan(Exact, r4.Base):
    """rt-nemesis business-logic-abuse:693: an unpinned plan is refused before the first production write."""

    def unpinned(self):
        p = self.root / "unpinned.json"
        p.write_text(json.dumps(fp.freeze(json.dumps(self.baseline))))
        return p

    def test_freeze_cli_requires_the_reviewed_head(self):
        with tempfile.TemporaryDirectory() as d:
            private = Path(d) / ".codex" / "private"
            private.mkdir(parents=True)
            src = Path(d) / "b.json"
            src.write_text(json.dumps(T.baseline()))
            r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "freeze_plan.py"), str(src),
                                str(private / "plan.json")], capture_output=True, text=True, timeout=60,
                               env={"HOME": d, "PATH": os.environ.get("PATH", "/usr/bin")})
            self.assertEqual(r.returncode, 2)
            self.assertIn("FREEZE_REFUSED: REVIEWED_HEAD_REQUIRED", r.stderr)
            self.assertFalse((private / "plan.json").exists())

    def test_init_refuses_an_unpinned_plan(self):
        self.assertExact("PLAN_REVIEWED_HEAD_NOT_PINNED", self.call, "init", plan=self.unpinned())
        self.assertEqual(os.listdir(self.run), [])

    def test_no_production_write_with_an_unpinned_plan(self):
        plan = self.unpinned()  # R8-Q1: the plan loader refuses it for every command
        for step in ("baseline", "decisions", "production-branch-repoint"):
            with patch.object(sr, "open_blockers", lambda n: []):
                self.assertExact("PLAN_REVIEWED_HEAD_NOT_PINNED", self.call, "begin", step, plan=plan)
        self.assertEqual(os.listdir(self.run), [])


# =========================================================================== 2. capacity per store
ROOM = {"source_files": 3, "available_bytes": 2 ** 32}


class CapacityPerStore(Exact, unittest.TestCase):
    """rt-counterfeit vacuous-success-condition:1751."""

    def ev(self, growths, source=1000):
        at = real_dt.datetime.now(U).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return {"measured_at": at, "stores": {m: {"source_bytes": source, **g}
                                              for m, g in zip(sorted(K.capacity_report.MEMBERS), growths)}}

    def verify(self, ev):
        # Round 10 (B3): capacity is measured after the step's UNKNOWN record; a stand-in run context with that record,
        # one second before the measurement this test builds.
        begun = (real_dt.datetime.now(U) - real_dt.timedelta(seconds=1)).isoformat()
        ctx = types.SimpleNamespace(chain=[{"step": "capacity", "status": "UNKNOWN", "at": begun}], m={"kind": "admission"})  # round 19: a sitting run also needs end_state_export
        return sr.verify("capacity", ev, None, {}, step="capacity", ctx=ctx)

    def test_a_growth_in_the_file_is_refused_whatever_it_says(self):
        """N24 (Andre, 2026-12-24): no client is there before opening, so a growth, 0, unknown or any number, is none that was measured."""
        for g in (0, 100, None, "x"):
            for who, name in enumerate(("compliance", "finance", "ledger", "legal", "seo")):
                with self.subTest(g, store=name):
                    rows = [dict(ROOM, one_client_growth_bytes=g) if i == who else ROOM for i in range(5)]
                    self.assertExact("CAPACITY_HOLD:" + name + ":GROWTH_IS_NOT_MEASURED_HERE", self.verify, self.ev(rows))

    def test_positive_control_todays_sizes_pass_and_the_record_says_what_they_are_not(self):
        self.assertExact("CAPACITY_EMPTY_MEASUREMENT:compliance,finance,ledger,legal,seo", self.verify, self.ev([ROOM] * 5, source=0))
        self.assertIn("growth is NOT measured in production", self.verify(self.ev([ROOM] * 5)))


# =========================================================================== 3. guard fatal facts in malformed evidence
class GuardFatalAlways(Exact, r4.Base):
    """rt-gremlin validation-inconsistent:2289; rt-inquisitor claim-falsified checklist:669; rt-mutagen M37."""

    def at_secret_commit(self):
        self.history(*before("secret-commit"))

    def begin_raw(self, raw):
        with patch.object(sr, "open_blockers", lambda n: []):
            return self.call("begin", "secret-commit", "--evidence", self.ev(None, raw))

    def fatal_variants(self):
        g = T.guard()
        text = json.dumps({**g, "railway_config_apply_used": True})
        past = json.dumps({**g, "compliance_deployments": [{"deployment_status": "RUNNING", "stopped_at": "listener"}]})
        return [
            ("dup_key+config_apply", text[:-1] + ', "railway_config_apply_used": false}', "RAILWAY_CONFIG_APPLY_USED"),
            ("zero_width+config_apply", text.replace("config.load", "config.load\u200b"), "RAILWAY_CONFIG_APPLY_USED"),
            ("nan+past_config_load", past[:-1] + ', "x": NaN}', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
            ("truncated+config_apply", '{"railway_config_apply_used": true, "compliance_deployments": [',
             "RAILWAY_CONFIG_APPLY_USED"),
            ("not_utf8+past", past.replace('"listener"', '"listener\xff"').encode("latin-1").decode("latin-1"),
             "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
        ]

    @rs.types_the_phrase()
    def test_fatal_fact_halts_even_when_strictly_malformed(self):
        for case, raw, code in self.fatal_variants():
            with self.subTest(case):
                __import__("runner2_support").restart(self)
                self.at_secret_commit()
                path = self.ev(None, "")
                Path(path).write_bytes(raw.encode("latin-1") if case == "not_utf8+past" else raw.encode())
                with patch.object(sr, "open_blockers", lambda n: []):
                    self.assertExact(code, self.call, "begin", "secret-commit", "--evidence", path)
                self.assertTrue(self.stopped())
                self.assertTrue((self.run / "STOP").exists())
                self.assertIsNone(self.status_of("secret-commit"))

    def test_positive_control_malformed_without_fatal_fact_leaves_the_run_open(self):
        """Positive control (passes on 246926d0 too): a duplicate key with no fatal fact is a plain refusal."""
        self.at_secret_commit()
        # Round 10 (rt-inquisitor C6): only text that names NO guard key may leave the run open; such text with a
        # duplicate key, or cut off, is a plain refusal.
        self.assertExact("EVIDENCE_DUPLICATE_KEY", self.begin_raw, '{"note": 1, "note": 2}')
        self.assertFalse(self.stopped())
        self.assertExact("EVIDENCE_MALFORMED", self.begin_raw, '{"note": "cut off')
        self.assertFalse(self.stopped())

    def test_raw_scan_of_unparsable_evidence(self):
        for text, code in (('{"railway_config_apply_used": true', "RAILWAY_CONFIG_APPLY_USED"),
                           ('{"railway_config_apply_used": false, "x": [', None),
                           ('{"railway_config_apply_used": fal', None),
                           ('{"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.lo', None),
                           ('{"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "listener"', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
                           ('{"compliance_deployments": [{"deployment_status": "RUNNING", "stopped_at": "con', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD")):
            with self.subTest(text):
                self.assertEqual(sr.guard_fatal_scan(text.encode()), code)

    def test_impossible_captured_at_is_malformed(self):
        self.at_secret_commit()
        self.assertExact("GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN", self.begin_raw,
                         json.dumps({**T.guard(), "captured_at": "2026-02-30T10:00:00Z"}))
        self.assertFalse(self.stopped())  # round 22 (Q-b)

    def test_m37_captured_at_check_is_pinned(self):
        """rt-mutagen M37: the captured_at check in guard_fatal_first refuses any bad value."""
        for bad in ("yesterday", 1734800000, "2026-W51-1T10:00:00Z", "2026-02-30T10:00:00Z"):
            with self.subTest(bad):
                self.assertExact("GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN", sr.guard_fatal_first, {**T.guard(), "captured_at": bad})


# =========================================================================== 4. stop completes a half-written halt
class StopCompletesFail(Exact, r4.Base):
    """rt-blackout partial-write-left:2328 (and the refusal text of failure-unhandled)."""

    def stop_cmd(self):
        return self.call("stop", "--run", str(self.run), "--plan", str(self.plan))

    def test_full_disk_on_the_fail_record_then_stop(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        real_link, links = os.link, [0]

        def faulty(a, b):
            links[0] += 1
            if links[0] == 2:  # 1st link: the chained STOP record; 2nd: the FAIL record of the open step
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_link(a, b)

        with rs.disk(link=faulty):
            msg = self.assertRefusedIn("FAIL_RECORD_UNWRITTEN:baseline", self.close, "baseline", None, "FAIL")
        self.assertNotIn("STOP_RECORD_UNWRITTEN", msg)
        self.assertEqual(sr.status(self.run)["tail"], K.sitting_runner.INTENT_WITHOUT_RECORD)
        self.assertEqual(self.stop_cmd(), 0)
        st = sr.status(self.run)
        self.assertEqual((st["chain"], st["stopped"]), ("VALID", True))
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(len(self.stop_records()), 1)

    def test_stop_record_without_fail_then_stop(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        run, _, _, _ = sr.open_run(self.run, self.plan)
        run.append("baseline", "STOP", note="crash before the FAIL intent")  # nothing after it
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")
        self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(sr.status(self.run)["chain"], "VALID")

    def test_stray_temporary_file_and_stop(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        (self.run / (".tmp-" + "c" * 32)).write_text("{")
        self.assertEqual(sr.status(self.run)["chain"], "INVALID:RUN_DIR_UNEXPECTED_ENTRY")  # round 22: whose it is nobody can prove: moved away by the operator
        self.assertEqual(self.stop_cmd(), 3)  # round 26: its records cannot be written while that file is there
        (self.run / (".tmp-" + "c" * 32)).unlink()
        self.assertEqual(self.stop_cmd(), 0)
        st = sr.status(self.run)
        self.assertEqual((st["chain"], st["stopped"]), ("VALID", True))
        self.assertEqual(self.status_of("baseline"), "FAIL")


# =========================================================================== 5. begin: error after a committed PASS
class BeginPassCommitted(Exact, r4.Base):
    """rt-blackout failure-unhandled:2437."""

    def test_disk_error_after_the_decisions_pass_is_reported_as_committed(self):
        self.history("baseline")
        real_fsync, hit = sr.fsync_dir, []

        def flaky(p):
            passed = any('"status":"PASS"' in f.read_text() and '"step":"decisions"' in f.read_text()
                         for f in Path(p).glob("rec-*.json")) if Path(p) == self.run else False
            if passed and len(hit) < 4:  # round 21: a single failure is tried again
                hit.append(1)
                raise OSError(errno.EIO, "Input/output error")
            return real_fsync(p)

        with patch.object(sr, "fsync_dir", flaky), patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("PASS_COMMITTED_THEN_OSError", self.call, "begin", "decisions")
        self.assertEqual(self.status_of("decisions"), "PASS")
        self.assertFalse(self.stopped())


# =========================================================================== 6. typed confirmation decoding
class ConfirmDecoding(Exact, r4.Base):
    """rt-gremlin crash-on-input:1549."""

    def tty(self, data):
        s = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="strict")
        s.isatty = lambda: True
        return s

    def test_undecodable_line_is_not_approved(self):
        with patch.object(sys, "stdin", self.tty(b"CLOSE \xe9\n")), contextlib.redirect_stdout(io.StringIO()):
            self.assertExact("NOT_APPROVED", REAL_CONFIRM, "CLOSE owner-limits PASS 01234567")

    def test_undecodable_confirmation_leaves_the_step_open(self):
        self.begin_open("owner-limits")
        with patch.object(sr, "confirm", REAL_CONFIRM), patch.object(sys, "stdin", self.tty(b"\xff\xfe\n")):
            self.assertExact("NOT_APPROVED", self.close, "owner-limits", T.staged("owner-limits"))
        self.assertEqual(self.status_of("owner-limits"), "UNKNOWN")
        self.assertFalse(self.stopped())


# =========================================================================== 7. freeze reads its inputs once
class FreezeSingleRead(Exact, unittest.TestCase):
    """rt-splitsecond toctou-window:441: phases and pins come from the same bytes."""

    def test_phases_and_pins_from_the_same_bytes(self):
        inputs = fp.read_inputs()
        text = inputs["release_images.json"].decode()
        old = re.findall("[0-9a-f]{64}", text)[0]
        variant = text.replace(old, "3" * 64).encode()
        inputs["release_images.json"] = variant
        plan = fp.freeze(json.dumps(synthetic_baseline()), "ab" * 20, inputs=inputs)
        self.assertEqual(plan["input_sha256"]["release_images.json"], hashlib.sha256(variant).hexdigest())
        self.assertIn("3" * 64, json.dumps(plan["phases"]))
        self.assertNotIn(old, json.dumps(plan["phases"]))

    def test_one_read_per_freeze(self):
        with patch.object(fp, "read_inputs", wraps=fp.read_inputs) as w:
            fp.freeze(json.dumps(synthetic_baseline()), "ab" * 20)
        self.assertEqual(w.call_count, 1)


# =========================================================================== 8. rt-mutagen #8 survivors
class MutantKills(Exact, r4.Base):
    """M17, M19, M22, M28, M30, M40 (M37 above, M34 by the positive control above). These pin behaviour 246926d0
    already had, so they are POSITIVE CONTROLS against 246926d0 (they pass there); what they prove is that each
    rt-mutagen #8 mutant, applied to the round-8 head, now fails the suite (r8/mutant-kills.log)."""

    def test_positive_control_m17_registry_breaking_before_the_claim_refuses(self):
        self.begin_open("new-resources")
        real = sr.verify_close

        def tear_then_verify(*a, **k):
            reg = sr.registry_dir()
            reg.mkdir(mode=0o700, exist_ok=True)
            (reg / ("e" * 64)).write_text('{"torn')  # another run crashed mid-claim (no tmp+link)
            return real(*a, **k)

        from runner2_support import plan_export  # round 12: ADOPT evidence
        ids = plan_export(self.frozen)
        with patch.object(sr, "verify_close", tear_then_verify):
            self.assertRefusedIn("EVIDENCE_MARKER_MALFORMED", self.close, "new-resources", ids)
        self.assertEqual((self.status_of("new-resources"), (self.run / "STOP").exists()), ("UNKNOWN", False))  # round 22: refused while it lasts
        (sr.registry_dir() / ("e" * 64)).unlink()
        self.assertEqual(self.close("new-resources", ids), 0)

    def test_m19_registry_io_error_is_no_answer(self):
        """Round 20: refused before anything is recorded, and no stop."""
        self.history("baseline")
        with patch.object(sr, "registry_state", side_effect=OSError(errno.EIO, "Input/output error")), \
                patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("EVIDENCE_REGISTRY_UNREADABLE:OSError", self.call, "begin", "decisions")
        self.assertEqual((sr.status(self.run)["stopped"], self.status_of("decisions")), (False, None))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.call("begin", "decisions"), 0)

    def test_positive_control_m22_status_exits_3_when_the_registry_is_busy(self):
        self.history("baseline")
        reg = sr.registry_dir()
        reg.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(reg, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.2):
                self.assertEqual(self.call("status"), 3)
        finally:
            os.close(fd)
        self.assertEqual(self.call("status"), 0)

    def test_positive_control_m28_octopus_merge_refuses(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / "repo"
            env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                   "HOME": t, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

            def git(*a):
                return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env,
                                      check=True).stdout.strip()
            repo.mkdir()
            git("init", "-q", "-b", "main")
            (repo / "f").write_text("base\n"); git("add", "f"); git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("checkout", "-qb", "lane"); (repo / "f").write_text("lane\n"); git("commit", "-qam", "lane")
            reviewed = git("rev-parse", "HEAD")
            git("checkout", "-qb", "side", base); (repo / "s").write_text("unreviewed\n"); git("add", "s")
            git("commit", "-qm", "side")
            git("checkout", "-q", "main")
            git("merge", "-q", "--no-ff", "-m", "octopus", reviewed, "side")
            octopus = git("rev-parse", "HEAD")
            self.assertEqual(len(git("rev-list", "--parents", "-n", "1", octopus).split()), 4)
            with patch.object(sr, "GIT_REPO", repo), patch.object(sr, "MERGE_BASE_COMMIT", base), \
                    patch.object(sr, "MAIN_REF", "refs/heads/main"):
                self.assertExact("MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD", sr.merge_commit_check, octopus, reviewed)

    def test_positive_control_m30_capture_equal_to_the_begin_instant_is_not_fresh(self):
        now = real_dt.datetime.now(U)
        after = (now - real_dt.timedelta(minutes=1)).isoformat()
        same = sr.canonical_instant(after.replace("+00:00", "Z"))
        self.assertExact("READBACK_NOT_FRESH", sr.fresh_capture, same, after, now, "READBACK")
        later = (now - real_dt.timedelta(minutes=1) + real_dt.timedelta(microseconds=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ")
        self.assertTrue(sr.fresh_capture(later, after, now, "READBACK"))

    def test_positive_control_m40_capture_window_is_thirty_minutes(self):
        now = real_dt.datetime.now(U)
        old = (now - real_dt.timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        ok = (now - real_dt.timedelta(minutes=29)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.assertExact("READBACK_NOT_FRESH", sr.fresh_capture, old, None, now, "READBACK")
        self.assertTrue(sr.fresh_capture(ok, None, now, "READBACK"))


# =========================================================================== 9. writer: bounded CLI stdout
class BoundedCliOutput(Exact, unittest.TestCase):
    """rt-siphon unbounded-input:225."""

    def cli(self):
        return po.CLI(binding_for(authorized(synthetic_baseline())))

    def test_oversized_output_refuses(self):
        args = [sys.executable, "-c", "import sys; sys.stdout.write('x' * 3_000_000)"]
        self.assertExact("CLI outcome unavailable", self.cli().call, args)

    def test_positive_control_small_output_is_returned(self):
        """Positive control (passes on 246926d0 too)."""
        self.assertEqual(self.cli().call([sys.executable, "-c", "print('railway 5.71.0')"]), "railway 5.71.0\n")


# =========================================================================== 10. report mailbox
class ReportMailbox(Exact, unittest.TestCase):
    """rt-gremlin malformed-input-accepted report_delivery:20, rt-nemesis business-logic-abuse:17."""

    def test_malformed_recipients_refuse(self):
        for addr in ("client@-example-.com", "client@a-.b-", "client@123.456", "client@localhost",
                     ".client.@example.com", "cl..ient@example.com", "client.@example.com"):
            with self.subTest(addr):
                self.assertExact("INVALID_MAILBOX", rd.mailbox, addr)

    def test_local_part_is_casefolded(self):
        self.assertEqual({rd.mailbox(a) for a in ("Client@Example.com", "client@example.com.", "CLIENT@EXAMPLE.COM")},
                         {"client@example.com"})

    def test_same_hostname_grammar_as_freeze_plan(self):
        self.assertEqual(rd.HOSTNAME.pattern, K.freeze_plan.HOSTNAME["re"])


# =========================================================================== 11. writer_binding CLI
class WriterBindingCli(unittest.TestCase):
    """rt-gremlin crash-on-input writer_binding:39 and the out-of-class __pycache__ note."""

    def run_cli(self, new_ids_text):
        with tempfile.TemporaryDirectory() as t:
            g = Path(t) / "deploy" / "gate5"
            shutil.copytree(GATE5, g, ignore=shutil.ignore_patterns("__pycache__"))
            private = Path(t) / "home" / ".codex" / "private"
            private.mkdir(parents=True)
            b = synthetic_baseline()
            (Path(t) / "orig.json").write_text(json.dumps(b))
            (Path(t) / "new.json").write_text(new_ids_text)
            (Path(t) / "inv.json").write_text(json.dumps(b))
            r = subprocess.run([sys.executable, str(g / "writer_binding.py"), str(Path(t) / "orig.json"),
                                str(Path(t) / "new.json"), str(Path(t) / "inv.json"), str(private / "b.json")],
                               capture_output=True, text=True, timeout=60,
                               env={"HOME": str(Path(t) / "home"), "PATH": os.environ.get("PATH", "/usr/bin")})
            return r, (g / "__pycache__").exists()

    def test_wrong_shapes_refuse_with_exit_2(self):
        for text in ("[1, 2]", "[" * 100000 + "]" * 100000):
            with self.subTest(text[:10]):
                r, _ = self.run_cli(text)
                self.assertEqual(r.returncode, 2, r.stderr[-300:])
                self.assertIn("BINDING_REFUSED", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_no_bytecode_next_to_the_gate5_files(self):
        r, pycache = self.run_cli(json.dumps({"services": {}, "volumes": {}}))
        self.assertEqual(r.returncode, 2, r.stderr[-300:])
        self.assertFalse(pycache, "writer_binding.py wrote deploy/gate5/__pycache__")


# =========================================================================== 12. ISO week-date instants
class WeekDateInstants(Exact, unittest.TestCase):
    """rt-gremlin encoding-confusion:567."""

    def test_week_dates_refuse_in_identity(self):
        for v in ("2026-W51-1T10:00:00Z", "2026W511T100000Z", "2026-W51-1T10:00:00+00:00"):
            with self.subTest(v):
                self.assertExact("EVIDENCE_TIMESTAMP_NOT_CANONICAL", sr.evidence_identity, {"captured_at": v})

    def test_positive_control_plain_values_are_not_instants(self):
        """Positive control (passes on 246926d0 too): years, dates without a zone and names stay plain strings."""
        for v in ("2026", "2026-12-21", "2026W51", "20261221", "2026-ledger"):
            with self.subTest(v):
                self.assertTrue(sr.evidence_identity({"x": v}))


if __name__ == "__main__":
    unittest.main()
