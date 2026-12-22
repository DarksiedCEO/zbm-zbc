"""Gate 5 sitting runner, round 8 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #8 of 246926d0.

Red team #8 (AEGIS run runner8-246926d-20261222T000858Z). Threat model as in round 6: Andre's account is trusted;
honest mistakes, crashes, outages, bad provider data, the operator's own STOP and plain bugs are in scope.

Claims, worded exactly: the tests in this file fail on 246926d0 (the input is accepted there, the check or the
argument does not exist there, or the outcome differs), EXCEPT the tests whose names start with
`test_positive_control_`: those pass on 246926d0 too and only pin behaviour that must keep working (no regression
proof). FounderLedger.test_real_ledger_when_present is SKIPPED wherever the coordinator's real ledger file is absent
(it was absent on the lane machine when this was written). The per-test result on 246926d0 is in
/home/claude/notes/gate5-runner2/r8/round8-tests-on-246926d0.log.
Offline and synthetic only: no Railway, no network, no keychain (the in-memory key store is injected); synthetic
founder ledgers only (the real one is written by the coordinator).
"""

import contextlib
import datetime as real_dt
import errno
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from runner2_support import authorized, binding_for, captured_at, deployment_id  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_sitting_runner import synthetic_baseline  # noqa: E402

U = real_dt.timezone.utc
REAL_CONFIRM = sr.confirm  # saved before any test patches it

LIVE_RESOLVED = ["D01-portal-before-writer", "D02-url-cutover-owner", "D03-owner-settings-scope",
                 "D04-cli-writes-vs-staged-changes", "D05-reference-readback", "D06-legacy-ledger-grant",
                 "D07-repo-sourced-services", "D08-ingress-closed-meaning", "D09-restart-and-crash-alerts",
                 "D10-compliance-seed", "D11-commission-mechanism", "D12-sitting-date",
                 "D13-backup-schedule-observation", "D15-writer-railway-session"]


def entry(**kw):
    e = {"id": "FA-20261221-1045-1", "at": "2026-12-21T10:45:00-08:00",
         "quote": "Let's go through them. One at a time if we need to.", "covers": list(LIVE_RESOLVED),
         "channel": "voice"}
    e.update(kw)
    return e


def ledger_bytes(*entries):
    return b"".join(json.dumps(e).encode() + b"\n" for e in entries)


PLANNED = ledger_bytes(entry(), entry(id="FA-20261211-2035-1", at="2026-12-11T20:35:00-08:00",
                                      quote="Let's go with the recommendations", covers=["D07-repo-sourced-services"]))


def live():
    return json.loads((GATE5 / "open_decisions.json").read_text())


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


# =========================================================================== A. founder approval ledger (redesign)
class FounderLedger(Exact, unittest.TestCase):
    """rt-puppeteer model-output-as-authority:224 (high) and untrusted-content-unseparated:165, rt-gremlin
    malformed-input-accepted freeze_plan:165, rt-inquisitor claim-falsified checklist:629: free-text quote matching is
    gone; only coordinator-written ledger entries that cover the decision count."""

    def ledger(self, data):
        return fp.parse_founder_ledger(data)

    def test_live_decisions_with_the_planned_ledger(self):
        rows, checked = fp.check_decisions_ledger(live(), self.ledger(PLANNED))
        self.assertTrue(checked)
        self.assertEqual(sorted(r["id"] for r in rows if r["status"] == "RESOLVED"), LIVE_RESOLVED)

    def test_unapproved_decision_refuses(self):
        d = live()
        d14 = next(r for r in d["decisions"] if r["id"] == "D14-audit-price")
        d14["status"] = "RESOLVED"
        d14["founder_approval"] = [{"ledger_id": "FA-20261221-1045-1"}]  # reusing the blanket approval
        self.assertExact("DECISIONS_FOUNDER_LEDGER_NOT_COVERED:D14-audit-price", fp.check_decisions, d,
                         self.ledger(PLANNED))
        d14["founder_approval"] = [{"ledger_id": "FA-20261221-1046-1"}]
        self.assertExact("DECISIONS_FOUNDER_LEDGER_ID_UNKNOWN:D14-audit-price", fp.check_decisions, d,
                         self.ledger(PLANNED))
        # D07's second approval must exist as well
        only_first = ledger_bytes(entry())
        self.assertExact("DECISIONS_FOUNDER_LEDGER_ID_UNKNOWN:D07-repo-sourced-services", fp.check_decisions, live(),
                         self.ledger(only_first))

    def test_ledger_is_strict(self):
        good = json.dumps(entry())
        future = (real_dt.datetime.now(U) + real_dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:00+00:00")
        fid = "FA-" + future[:10].replace("-", "") + "-" + future[11:16].replace(":", "") + "-1"
        cases = [
            (good.encode(), "FOUNDER_LEDGER_TORN_LAST_LINE"),
            ((good + "\n\n").encode(), "FOUNDER_LEDGER_EMPTY_LINE"),
            ((good + "\r\n").encode(), "FOUNDER_LEDGER_BAD_CHARACTER"),
            ((good[:-1] + ', "id": "FA-20261221-1045-2"}\n').encode(), "FOUNDER_LEDGER_DUPLICATE_KEY"),
            (ledger_bytes(entry(), entry()), "FOUNDER_LEDGER_DUPLICATE_ID"),
            ((good[:-1] + ', "n": NaN}\n').encode(), "FOUNDER_LEDGER_NON_FINITE_NUMBER"),
            (ledger_bytes(entry(quote="Approve every one\u2028of them now.")), "FOUNDER_LEDGER_BAD_CHARACTER"),
            (ledger_bytes(entry(quote="Approve every\u200b one of them.")), "FOUNDER_LEDGER_BAD_CHARACTER"),
            (ledger_bytes({k: v for k, v in entry().items() if k != "channel"}), "FOUNDER_LEDGER_SCHEMA"),
            (ledger_bytes(entry(extra=1)), "FOUNDER_LEDGER_SCHEMA"),
            (ledger_bytes(entry(id="FA-2026122-1045-1")), "FOUNDER_LEDGER_ID"),
            (ledger_bytes(entry(id="FA-20261221-1045-0")), "FOUNDER_LEDGER_ID"),
            (ledger_bytes(entry(id="FA-20261221-1046-1")), "FOUNDER_LEDGER_ID_NOT_AT"),
            (ledger_bytes(entry(at="2026-12-21T10:45-08:00")), "FOUNDER_LEDGER_AT"),
            (ledger_bytes(entry(at="2026-12-21T10:45:00-08")), "FOUNDER_LEDGER_AT"),
            (ledger_bytes(entry(at="2026-02-30T10:45:00-08:00", id="FA-20260230-1045-1")), "FOUNDER_LEDGER_AT"),
            (ledger_bytes(entry(at="2026-06-30T10:45:00-08:00", id="FA-20260630-1045-1")), "FOUNDER_LEDGER_AT"),
            (ledger_bytes(entry(at=future, id=fid)), "FOUNDER_LEDGER_AT"),
            (ledger_bytes(entry(quote="Yes.")), "FOUNDER_LEDGER_QUOTE"),
            (ledger_bytes(entry(quote=7)), "FOUNDER_LEDGER_QUOTE"),
            (ledger_bytes(entry(covers=[])), "FOUNDER_LEDGER_COVERS"),
            (ledger_bytes(entry(covers=["D07-repo-sourced-services"] * 2)), "FOUNDER_LEDGER_COVERS"),
            (ledger_bytes(entry(covers=["admission"])), "FOUNDER_LEDGER_COVERS"),
            (ledger_bytes(entry(covers="D07-repo-sourced-services")), "FOUNDER_LEDGER_COVERS"),
            (ledger_bytes(entry(channel="claude")), "FOUNDER_LEDGER_CHANNEL"),
            (b"\xff" + PLANNED, "FOUNDER_LEDGER_NOT_UTF8"),
            (b"[1]\n", "FOUNDER_LEDGER_SCHEMA"),
            (b"{\n", "FOUNDER_LEDGER_MALFORMED"),
        ]
        for data, code in cases:
            with self.subTest(code=code, data=data[:70]):
                self.assertExact(code, self.ledger, data)
        with patch.object(fp, "FOUNDER_LEDGER_LIMIT", len(PLANNED) - 1):
            self.assertExact("FOUNDER_LEDGER_TOO_LARGE", self.ledger, PLANNED)
        self.assertEqual(self.ledger(b""), {})  # an empty ledger approves nothing

    def test_ledger_file_reading(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "founder-approvals.jsonl"
            self.assertIsNone(fp.load_founder_ledger(str(f)))  # absent: the check is skipped (documented residual)
            f.write_bytes(PLANNED)
            self.assertEqual(sorted(fp.load_founder_ledger(str(f))), ["FA-20261211-2035-1", "FA-20261221-1045-1"])
            link = Path(t) / "link.jsonl"
            link.symlink_to(f)
            self.assertExact("FOUNDER_LEDGER_UNREADABLE", fp.load_founder_ledger, str(link))
            self.assertExact("FOUNDER_LEDGER_UNREADABLE", fp.load_founder_ledger, t)  # a directory
            with patch.object(fp, "FOUNDER_LEDGER", str(f)):
                self.assertTrue(fp.check_decisions_ledger(live())[1])  # read from FOUNDER_LEDGER by default
                f.write_bytes(PLANNED[:-1])
                self.assertExact("FOUNDER_LEDGER_TORN_LAST_LINE", fp.check_decisions, live())

    def test_quotes_in_open_decisions_are_never_read(self):
        """The old {date, quote, source} form refuses whatever the quote says (nothing is matched against notes)."""
        d = live()
        r = next(x for x in d["decisions"] if x["status"] == "RESOLVED")
        r["founder_approval"] = [{"date": "2026-12-21T10:45-08:00", "source": fp.FOUNDER_LEDGER,
                                  "quote": "Let's go through them. One at a time if we need to."}]
        self.assertExact("DECISIONS_FOUNDER_APPROVAL_MISSING:" + r["id"], fp.check_decisions, d, None)

    def test_runner_reads_the_ledger_and_says_whether_it_checked(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "founder-approvals.jsonl"
            run = Path(t) / "run"
            run.mkdir(mode=0o700)
            frozen = fp.freeze(json.dumps(synthetic_baseline()), "ab" * 20)
            with patch.object(sr.freeze_plan, "FOUNDER_LEDGER", str(f)), patch.object(sr, "PRIVATE_ROOT", Path(t)):
                sr._reset_snapshot()
                self.addCleanup(sr._reset_snapshot)
                note = sr.verify("decisions", None, run, frozen)
                self.assertIn("founder ledger not present on this machine: founder approval check SKIPPED", note)
                f.write_bytes(PLANNED)
                note = sr.verify("decisions", None, run, frozen)
                self.assertIn("founder approvals checked against the founder ledger", note)
                f.write_bytes(ledger_bytes(entry(covers=["D01-portal-before-writer"])))
                self.assertExact("DECISIONS_FOUNDER_LEDGER_NOT_COVERED:D02-url-cutover-owner", sr.open_blockers,
                                 "baseline")

    def test_real_ledger_when_present(self):
        """The coordinator's real ledger (lane machine only): when present it must parse and cover the live file."""
        if not os.path.exists(fp.FOUNDER_LEDGER):
            self.skipTest("founder ledger not present on this machine")
        rows, checked = fp.check_decisions_ledger(live())
        self.assertTrue(checked)


# =========================================================================== B. production readback per service
class ReadbackPerService(Exact, r4.Base):
    """rt-revenant stale-state-accepted:2155 (high), rt-counterfeit vacuous-success-condition:2155 (high), :2190 and
    :1814, rt-revenant :2148: every service a step redeploys must show a deployment id never recorded for it before;
    ids are distinct across services; routing's Ledger row is fresh and new too."""

    THREE = ("detection", "orchestrator", "stripe-gateway")

    def secret_commit_ev(self, services):
        # the writer staged compliance, ledger and orchestrator (T.WRITER_NAMES): ledger and orchestrator redeploy
        return {"staged_services": ["compliance", "ledger", "orchestrator"], "staged_names": T.WRITER_NAMES,
                "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "services": services}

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
        three = T.readback(self.THREE)
        three["detection"] = self.again(rows["detection"])  # only detection kept its merge deployment
        ev = {**T.staged("routing"), "services": {**three, "ledger": T.ledger_row()}}
        self.assertExact("READBACK_REPLAYED:detection:merge", self.close, "routing", ev)
        ledger_again = T.ledger_row(deployment_id=rows["ledger"]["deployment_id"])  # Ledger not redeployed either
        ev = {**T.staged("routing"), "services": {**T.readback(self.THREE), "ledger": ledger_again}}
        self.assertExact("READBACK_REPLAYED:ledger:merge", self.close, "routing", ev)
        self.assertEqual(self.status_of("routing"), "UNKNOWN")

    def test_routing_ledger_row_is_fresh_and_identified(self):
        self.merged()
        self.to_routing()
        for bad, code in (({"source": "image", "image_sha256": T.LEDGER_OWNER_SHA}, "READBACK_LEDGER_NOT_OWNER_IMAGE"),
                          (T.ledger_row(captured_at=captured_at(-3600)), "READBACK_NOT_FRESH"),
                          (T.ledger_row(deployment_id="not-a-uuid"), "READBACK_DEPLOYMENT_ID:ledger")):
            with self.subTest(code):
                ev = {**T.staged("routing"), "services": {**T.readback(self.THREE), "ledger": bad}}
                self.assertExact(code, self.close, "routing", ev)
        ev = {**T.staged("routing"), "services": {**T.readback(self.THREE), "ledger": T.ledger_row()}}
        self.assertEqual(self.close("routing", ev), 0)
        self.assertIn("ledger", sr.chain_facts(sr.load_chain(self.run, *sr.load_manifest(self.run)), "routing")
                      ["readback_deployments"])

    def test_secret_commit_staged_service_not_redeployed_refuses(self):
        rows = self.merged()
        self.to_secret_commit()
        new = T.readback()
        new["orchestrator"] = self.again(rows["orchestrator"])  # staged (writer names on it), kept merge's id
        self.assertExact("READBACK_REPLAYED:orchestrator:merge", self.close, "secret-commit", self.secret_commit_ev(new))
        self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")

    def test_positive_control_unstaged_service_may_keep_its_id(self):
        """Positive control (passes on 246926d0 too): detection and stripe-gateway are not in secret-commit's staged
        set, so they may keep merge's ids; the staged ones are new. Pins that the rule is per service, not any-row
        (kills rt-mutagen M34's over-refusal direction)."""
        rows = self.merged()
        self.to_secret_commit()
        new = T.readback()
        for n in ("detection", "stripe-gateway"):
            new[n] = self.again(rows[n])
        self.assertEqual(self.close("secret-commit", self.secret_commit_ev(new)), 0)

    def test_secret_commit_note_names_only_checked_services(self):
        self.merged()
        self.to_secret_commit()
        self.assertEqual(self.close("secret-commit", self.secret_commit_ev(T.readback())), 0)
        rec = sr.chain_record(sr.load_chain(self.run, *sr.load_manifest(self.run)), "secret-commit", "PASS")
        self.assertIn("new deployment ids: ledger,orchestrator", rec["note"])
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
        from runner2_support import chain_pass
        plan = self.unpinned()
        chain_pass(self.run, plan, "baseline")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("PLAN_REVIEWED_HEAD_NOT_PINNED", self.call, "begin", "decisions", plan=plan)
        chain_pass(self.run, plan, "decisions")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("PLAN_REVIEWED_HEAD_NOT_PINNED", self.call, "begin", "production-branch-repoint",
                             plan=plan)
        self.assertIsNone(self.status_of("production-branch-repoint"))


# =========================================================================== 2. capacity per store
class CapacityPerStore(Exact, unittest.TestCase):
    """rt-counterfeit vacuous-success-condition:1751."""

    def ev(self, growths, source=1000):
        at = real_dt.datetime.now(U).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return {"measured_at": at, "stores": {m: {"source_bytes": source, "one_client_growth_bytes": g}
                                              for m, g in zip(sorted(sr.capacity_report.MEMBERS), growths)}}

    def verify(self, ev):
        return sr.verify("capacity", ev, None, {}, step="capacity")

    def test_any_zero_growth_store_holds(self):
        for g in ([0, 0, 0, 0, 100], [0, 100, 100, 100, 100], [100, 100, 100, 100, 0]):
            with self.subTest(g):
                self.assertExact("CAPACITY_HOLD", self.verify, self.ev(g))

    def test_positive_control_unknown_growth_holds_and_measured_passes(self):
        """Positive control (passes on 246926d0 too)."""
        self.assertExact("CAPACITY_HOLD", self.verify, self.ev([None, 100, 100, 100, 100]))
        self.assertExact("CAPACITY_EMPTY_MEASUREMENT", self.verify, self.ev([0, 0, 0, 0, 0], source=0))
        self.assertIn("below manual threshold", self.verify(self.ev([100] * 5)))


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

    def test_fatal_fact_halts_even_when_strictly_malformed(self):
        for case, raw, code in self.fatal_variants():
            with self.subTest(case):
                self.tearDown()
                self.setUp()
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
        text = json.dumps(T.guard())
        self.assertExact("EVIDENCE_DUPLICATE_KEY", self.begin_raw, text[:-1] + ', "railway_config_apply_used": false}')
        self.assertFalse(self.stopped())
        # a file cut off inside an allowed value is not a fatal fact by itself
        cut = text[:text.index('"config.load"') + 5]
        self.assertExact("EVIDENCE_MALFORMED", self.begin_raw, cut)
        self.assertFalse(self.stopped())

    def test_raw_scan_of_unparsable_evidence(self):
        for text, code in (('{"railway_config_apply_used": true', "RAILWAY_CONFIG_APPLY_USED"),
                           ('{"railway_config_apply_used": false, "x": [', None),
                           ('{"railway_config_apply_used": fal', None),
                           ('{"c": [{"deployment_status": "CRASHED", "stopped_at": "config.lo', None),
                           ('{"c": [{"deployment_status": "CRASHED", "stopped_at": "listener"', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
                           ('{"c": [{"deployment_status": "RUNNING", "stopped_at": "con', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD")):
            with self.subTest(text):
                self.assertEqual(sr.guard_fatal_scan(text.encode()), code)

    def test_impossible_captured_at_is_malformed_and_fatal(self):
        self.at_secret_commit()
        self.assertExact("GUARD_EVIDENCE_MALFORMED", self.begin_raw,
                         json.dumps({**T.guard(), "captured_at": "2026-02-30T10:00:00Z"}))
        self.assertTrue(self.stopped())

    def test_m37_captured_at_check_is_pinned(self):
        """rt-mutagen M37: the captured_at check in guard_fatal_first is the fatal one, for any bad value."""
        for bad in ("yesterday", 1734800000, "2026-W51-1T10:00:00Z", "2026-02-30T10:00:00Z"):
            with self.subTest(bad):
                self.assertExact("GUARD_EVIDENCE_MALFORMED", sr.guard_fatal_first, {**T.guard(), "captured_at": bad})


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

        with patch.object(sr.os, "link", faulty):
            msg = self.assertRefusedIn("FAIL_RECORD_UNWRITTEN:baseline", self.close, "baseline", None, "FAIL")
        self.assertNotIn("STOP_RECORD_UNWRITTEN", msg)
        self.assertEqual(sr.status(self.run)["tail"], sr.INTENT_WITHOUT_RECORD)
        self.assertEqual(self.stop_cmd(), 2)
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
        self.assertEqual(self.stop_cmd(), 2)
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(sr.status(self.run)["chain"], "VALID")

    def test_stray_temporary_file_is_removed_after_stop(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        (self.run / (".tmp-" + "c" * 32)).write_text("{")
        self.assertTrue(sr.status(self.run)["chain"].startswith("UNCOMMITTED_TAIL"))
        self.assertEqual(self.stop_cmd(), 2)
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
            if passed and not hit:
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
        self.assertEqual(plan["input_sha256"]["release_images.json"], fp.sha(variant))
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

    def test_positive_control_m17_registry_breaking_before_the_claim_halts(self):
        self.begin_open("new-resources")
        real = sr.verify_close

        def tear_then_verify(*a, **k):
            reg = sr.registry_dir()
            reg.mkdir(mode=0o700, exist_ok=True)
            (reg / ("e" * 64)).write_text('{"torn')  # another run crashed mid-claim (no tmp+link)
            return real(*a, **k)

        ids = {"services": {n: deployment_id() for n in ("compliance", "coordinator", "observer", "backup-trigger",
                                                         "client-portal")},
               "volumes": {n: deployment_id() for n in ("compliance", "coordinator", "observer")}}
        with patch.object(sr, "verify_close", tear_then_verify):
            msg = self.assertRefusedIn("EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED", self.close, "new-resources", ids)
        self.assertTrue((self.run / "STOP").exists(), msg)
        self.assertEqual(self.status_of("new-resources"), "FAIL")

    def test_positive_control_m19_registry_io_error_halts(self):
        self.history("baseline")
        with patch.object(sr, "registry_state", side_effect=OSError(errno.EIO, "Input/output error")), \
                patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED:OSError", self.call, "begin", "decisions")
        self.assertTrue((self.run / "STOP").exists())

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
        self.assertEqual(rd.HOSTNAME.pattern, fp.HOSTNAME.pattern)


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
