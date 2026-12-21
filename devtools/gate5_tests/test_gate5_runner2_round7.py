"""Gate 5 sitting runner, round 7 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #7 of 3135403d.

Red team #7 (AEGIS run runner7-3135403-20261221T225451Z). Threat model as in round 6: Andre's account is trusted;
honest mistakes, crashes, outages, bad provider data, the operator's own STOP and plain bugs are in scope. Every
test here fails on 3135403d (the input is accepted there, or the check does not exist) and passes on the round-7
head. Offline and synthetic only: no Railway, no network, no keychain (the in-memory key store is injected).
"""

import contextlib
import copy
import datetime as real_dt
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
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
import writer_binding as wb  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from runner2_support import captured_at, deployment_id  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_gate5_runner2_round4b import binding  # noqa: E402

U = real_dt.timezone.utc


def stamp(delta_seconds):
    return (real_dt.datetime.now(U) + real_dt.timedelta(seconds=delta_seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Exact:
    def assertExact(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused, po.Refused, wb.Refused, rd.Refused)) as cm:
            fn(*a, **k)
        self.assertEqual(str(cm.exception), code)

    def assertRefused(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused)) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))
        return str(cm.exception)


# =========================================================================== 1. founder quote (redesigned rule)
class FounderQuoteRule(Exact, unittest.TestCase):
    """rt-inquisitor claim-falsified checklist:607 (high), rt-gremlin and rt-puppeteer :165: a founder quote counts
    only right after a line-start `Andre:` / `Andre (...):` attribution, and the approval must EQUAL it."""

    LOG = ('## 2026-12-21 10:45 PT - Andre (voice)\n'
           'Andre (voice, verbatim): "Yes, approve every one of them as written."\n'
           'Andre: "No. Do not resolve D12 by moving the first due earlier."\n'
           'Asked: "May I mark D07 resolved as written?" Andre: "No, keep it open please."\n'
           '- Q7 (Claude, question for Andre): "Do you approve dropping the stale limit?"\n'
           'Reading: Andre "approves every decision on this list".\n'
           'Recommendation to Andre: "Resolve all of the open decisions today."\n'
           'Andrea: "This is somebody else entirely."\n'
           'Andre: "Can we approve all of the decisions now?"\n'
           '  Andre (voice): "Go ahead with the sitting tomorrow."\n')

    def check(self, quote, date="2026-12-21T10:45-08:00", text=None):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "log.md"
            src.write_text(self.LOG if text is None else text)
            d = {"decisions": [{"id": "DY", "status": "RESOLVED", "blocks": ["admission"],
                                "founder_approval": [{"date": date, "quote": quote, "source": str(src)}]}]}
            with patch.object(fp, "APPROVAL_SOURCES", (str(src),)):
                return fp.check_decisions(d)

    def test_attributed_quotes_count(self):
        self.assertTrue(self.check("Yes, approve every one of them as written."))
        self.assertTrue(self.check("No. Do not resolve D12 by moving the first due earlier."))
        self.assertTrue(self.check("Go ahead with the sitting tomorrow."))  # leading whitespace only

    def test_everything_else_never_counts(self):
        for quote in ("May I mark D07 resolved as written?",          # 'Asked:' line
                      "No, keep it open please.",                      # attribution not at line start
                      "Do you approve dropping the stale limit?",     # question to Andre
                      "approves every decision on this list",          # 'Reading:' line
                      "Resolve all of the open decisions today.",      # recommendation to Andre
                      "This is somebody else entirely.",               # 'Andrea' is not 'Andre'
                      "Can we approve all of the decisions now?",      # Andre's own question is not an approval
                      "resolve D12 by moving the first due earlier",  # a fragment that drops his 'Do not'
                      "Yes, approve every one of them"):               # a fragment of a real approval
            with self.subTest(quote):
                self.assertExact("DECISIONS_FOUNDER_QUOTE_NOT_IN_SOURCE:DY", self.check, quote)

    def test_approval_dates_are_plausible(self):
        good = "Yes, approve every one of them as written."
        for date in ("9999-12-31T23:59:59+00:00", "1970-01-01T00:00:00+00:00", "2026-06-30T23:59:59+00:00",
                     (real_dt.datetime.now(U) + real_dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")):
            with self.subTest(date):
                self.assertExact("DECISIONS_FOUNDER_APPROVAL_MISSING:DY", self.check, good, date)
        self.assertTrue(self.check(good, "2026-07-01T00:00:00+00:00"))

    def test_real_sources_parse_to_attributed_quotes_only(self):
        """The two real approval logs (lane machine only): whatever they hold, every counted quote is the text right
        after a line-start attribution (the coordinator fixes the sources; see NOTES round 7)."""
        for path in fp.APPROVAL_SOURCES:
            if not os.path.exists(path):
                continue
            lines = Path(path).read_text(errors="replace").splitlines()
            for q in fp.founder_quotes("\n".join(lines)):
                self.assertTrue(any(fp.ATTRIBUTED_QUOTE.match(x) and fp._words(fp.ATTRIBUTED_QUOTE.match(x).group(1)) == q
                                    for x in lines), q)


# =========================================================================== 2. registry STOP consistency
class RegistryStop(Exact, r4.Base):
    """rt-inquisitor claim-falsified checklist:589 (high), rt-counterfeit vacuous-success-condition:1552,
    rt-splitsecond race-exploited:1548, rt-blackout partial-write-left:1264."""

    def unreadable_marker(self):
        reg = self.root / sr.REGISTRY_NAME
        reg.mkdir(mode=0o700, exist_ok=True)
        m = reg / ("c" * 64)
        m.write_text("{")
        return m

    def test_broken_registry_halts_a_run_without_evidence_history(self):
        self.begin_open("baseline")
        marker = self.unreadable_marker()
        r = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIsInstance(r, sr.Refused)
        self.assertTrue(str(r).startswith("EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED:"), r)
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertTrue((self.run / "STOP").exists())
        self.assertEqual(len(self.stop_records()), 1)
        marker.unlink()  # readable again (or removed while investigating): the run stays stopped
        later = self.try_call("close", "baseline", "--result", "PASS", "--evidence", self.ev(self.baseline))
        self.assertIsInstance(later, sr.Refused)
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_keystore_refusal_on_the_registry_is_a_stop_in_status_and_begin(self):
        self.history("baseline")
        self.ks.get_registry = lambda rid: (_ for _ in ()).throw(sr.Refused("KEYSTORE_READ_FAILED"))
        st = sr.status(self.run)
        self.assertEqual(st["registry"], "BROKEN:KEYSTORE_READ_FAILED")
        self.assertTrue(st["stopped"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sr.main(["status", "--run", str(self.run)]), 2)
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "decisions")
        self.assertIn("EVIDENCE_REGISTRY_BROKEN_RUN_STOPPED:KEYSTORE_READ_FAILED", str(r))

    def test_status_reads_the_registry_under_its_lock(self):
        self.history("baseline")
        held, release = threading.Event(), threading.Event()

        def holder():
            with sr.RegistryLock():
                held.set()
                release.wait(10)

        t = threading.Thread(target=holder)
        t.start()
        try:
            held.wait(5)
            with patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.2):
                st = sr.status(self.run)
        finally:
            release.set()
            t.join()
        self.assertEqual(st["registry"], "BUSY")  # waited for the lock: never a half-done claim read as BROKEN
        self.assertFalse(st["stopped"])
        self.assertEqual(sr.status(self.run)["registry"], "VALID")

    def test_concurrent_claims_never_show_broken(self):
        """rt-splitsecond: claims by another run between status's anchor read and its listing."""
        self.history("baseline")
        real_get = self.ks.get_registry
        claims = []

        def slow_get(rid):
            v = real_get(rid)
            if not claims:  # another run claims twice right after status read the anchor
                claims.append(1)
                t = threading.Thread(target=lambda: [sr.claim_evidence(uuid.uuid4().hex * 2, "other", "baseline",
                                                                       self.ks) for _ in range(2)])
                t.start()
                t.join(0.5)
                claims.append(t)
            return v

        self.ks.get_registry = slow_get
        st = sr.status(self.run)
        claims[-1].join(10)
        self.ks.get_registry = real_get
        self.assertNotIn("BROKEN", st["registry"])
        self.assertFalse(st["stopped"])

    def test_stray_tmp_is_an_uncommitted_tail_and_stop_works(self):
        self.begin_open("baseline")
        (self.run / (".tmp-" + uuid.uuid4().hex)).write_bytes(b"{")  # a record write killed before its link
        st = sr.status(self.run)
        self.assertTrue(st["stopped"], st)
        self.assertTrue(st["chain"].startswith("UNCOMMITTED_TAIL:"), st)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])
        self.assertEqual(rc, 2)
        m = json.loads((self.run / "manifest.json").read_text())
        self.assertEqual(self.ks.get_stop(m["run_id"]), "STOP")
        self.assertTrue((self.run / "STOP").exists())
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(len(self.stop_records()), 1)

    def test_intent_without_record_can_be_stopped(self):
        self.begin_open("baseline")
        m = json.loads((self.run / "manifest.json").read_text())
        seq, _, _ = sr.parse_head(self.ks.get_head(m["run_id"]))
        self.ks.set_head(m["run_id"], sr.head_value(seq + 1, "d" * 64, "PASS"))  # killed after the PASS intent
        self.assertTrue(sr.status(self.run)["stopped"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 2)
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(sr.status(self.run)["chain"], "VALID")


# =========================================================================== 3. binding TOCTOU and builder overlap
class BindingBytes(Exact, r4.Base):
    """rt-splitsecond toctou-window:2283; rt-usurper mass-assignment:writer_binding.py:37."""

    def begin_writer(self, on_launch):
        self.history(*before("secret-provision"))
        f = self.root / "binding.json"
        f.write_text(json.dumps(binding(self.baseline)))
        launches = []

        def fake(args, timeout):
            launches.append(args)
            on_launch(f, args)
            return type("R", (), {"returncode": 2})()

        with patch.object(sr, "open_blockers", lambda n: []), self.writer_patch(fake):
            self.try_call("begin", "secret-provision", "--binding", str(f), "--evidence",
                          self.ev({"environment_staged_changes": 0}))
        return f, launches

    def test_validated_bytes_are_bound_and_handed_to_the_writer(self):
        seen = {}
        f, launches = self.begin_writer(lambda f, args: seen.update(data=f.read_bytes()))
        args = launches[0]
        want = hashlib.sha256(seen["data"]).hexdigest()
        self.assertEqual(args[args.index("--binding-sha256") + 1], want)
        unknown = next(json.loads(p.read_text()) for p in self.records()
                       if '"secret-provision"' in p.read_text() and '"UNKNOWN"' in p.read_text())
        self.assertEqual(unknown["facts"], {"binding_sha256": want})

    def test_writer_refuses_a_binding_changed_after_validation(self):
        outcome, calls = [], []

        class CLI:
            def __init__(self, binding):
                calls.append("cli")

        def swap(f, args):
            b = json.loads(f.read_text())
            b["services"]["compliance"]["id"] = str(uuid.uuid4())  # regenerated with other service ids
            f.write_text(json.dumps(b))
            with patch.object(po, "CLI", CLI), patch.object(po.resource, "setrlimit", lambda *a: None), \
                    patch.object(po.os, "umask", lambda *a: 0):
                try:
                    po.main(args[args.index("--apply"):])
                    outcome.append("ran")
                except po.Refused as e:
                    outcome.append(str(e))

        _, launches = self.begin_writer(swap)
        self.assertEqual(len(launches), 1)
        self.assertEqual(outcome, ["BINDING_SHA_MISMATCH"])
        self.assertEqual(calls, [])  # refused before any CLI call

    def test_writer_requires_the_digest(self):
        args = ["--apply", "--binding", "b", "--state", "s", *["--confirm-" + f for f in sr.WRITER_FLAGS]]
        with patch.object(po, "read_binding", side_effect=AssertionError("must not read")):
            self.assertRaises(po.Refused, po.main, args)

    def test_builder_refuses_new_ids_that_name_an_existing_role(self):
        original = self.baseline
        new_ids = {"services": {"ledger": str(uuid.uuid4())}, "volumes": {}}
        self.assertExact("NEW_IDS_OVERLAP_BASELINE", wb.build, original, new_ids, {"environment": original["environment"],
                                                                                 "services": []})


# =========================================================================== 4. merge proof: effect still on main
def git_fixture(root):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "HOME": str(root), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    repo = root / "g"
    repo.mkdir()

    def git(*a):
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, env=env,
                              check=True).stdout.strip()

    def commit(f, text, msg):
        (repo / f).write_text(text)
        git("add", f)
        git("commit", "-qm", msg)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    base = commit("f", "base\n", "base")
    git("checkout", "-qb", "lane")
    reviewed = commit("f", "lane\n", "lane")
    commit("x", "lane two\n", "lane two")
    git("checkout", "-q", "-b", "extra")
    extra = commit("y", "unreviewed\n", "unreviewed")
    git("checkout", "-q", "lane")
    reviewed = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    squash_tree = git("rev-parse", reviewed + "^{tree}")
    squash = git("commit-tree", squash_tree, "-p", base, "-m", "squash")
    git("update-ref", "refs/heads/main", squash)
    git("reset", "-q", "--hard", squash)
    later = commit("z", "main later\n", "main later")
    git("revert", "--no-edit", squash)
    reverted_tip = git("rev-parse", "HEAD")
    # a second history: a true merge whose second parent is NOT exactly the reviewed head (head plus one more)
    git("checkout", "-q", "-b", "main2", base)
    git("merge", "-q", "--no-ff", "-m", "merge lane plus extra", extra)
    merge_extra = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "main3", base)
    git("merge", "-q", "--no-ff", "-m", "merge lane", reviewed)
    merge_exact = git("rev-parse", "HEAD")
    commit("w", "after\n", "after the merge")
    git("checkout", "-q", "main")
    return repo, base, reviewed, squash, later, reverted_tip, merge_extra, merge_exact


class MergeStillOnMain(Exact, unittest.TestCase):
    """rt-revenant stale-state-accepted:1912 (squash later reverted on main); rt-nemesis out-of-class :1917."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        (self.repo, self.base, self.reviewed, self.squash, self.later, self.reverted, self.merge_extra,
         self.merge_exact) = git_fixture(Path(self.tmp.name))
        for p in (patch.object(sr, "GIT_REPO", self.repo), patch.object(sr, "MERGE_BASE_COMMIT", self.base)):
            p.start()
            self.addCleanup(p.stop)

    def ref(self, name):
        return patch.object(sr, "MAIN_REF", "refs/heads/" + name)

    def test_squash_still_on_main_passes(self):
        subprocess.run(["git", "-C", str(self.repo), "branch", "-f", "before-revert", self.later], check=True,
                       capture_output=True)
        with self.ref("before-revert"):
            self.assertIn("tip still holds", sr.merge_commit_check(self.squash, self.reviewed))

    def test_squash_reverted_on_main_refuses(self):
        with self.ref("main"):
            self.assertExact("MERGE_REVERTED_ON_MAIN", sr.merge_commit_check, self.squash, self.reviewed)

    def test_true_merge_must_bring_in_exactly_the_reviewed_head(self):
        with self.ref("main2"):
            self.assertExact("MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD", sr.merge_commit_check, self.merge_extra,
                             self.reviewed)
        with self.ref("main3"):
            self.assertIn("tip still holds", sr.merge_commit_check(self.merge_exact, self.reviewed))


# =========================================================================== 5. readback replay and freshness
class ReadbackReplay(Exact, r4.Base):
    """rt-revenant replay-accepted:2012 and stale-state-accepted:1675."""

    def secret_commit_ev(self, services):
        return {"staged_services": ["compliance", "ledger", "orchestrator"], "staged_names": T.WRITER_NAMES,
                "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "services": services}

    def merged(self):
        """merge closed PASS with a real readback; returns its rows."""
        self.begin_open("merge")
        rows = T.readback()
        self.assertEqual(self.close("merge", T.merge_evidence(rows)), 0)
        return rows

    def to_secret_commit(self):
        self.history("new-resources", "closed-configuration", "secret-provision")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "secret-commit", "--evidence", self.ev(T.guard()))

    def test_merge_rows_replayed_into_secret_commit_refuse(self):
        rows = self.merged()
        self.to_secret_commit()
        replay = {n: {**r, "captured_at": captured_at(1)} for n, r in rows.items()}  # same deployments, new stamp
        self.assertExact("READBACK_REPLAYED:merge", self.close, "secret-commit", self.secret_commit_ev(replay))
        self.assertEqual(self.close("secret-commit", self.secret_commit_ev(T.readback())), 0)

    def test_rows_replayed_into_routing_refuse(self):
        rows = self.merged()
        self.history("new-resources", "closed-configuration", "secret-provision", "secret-commit",
                     "compliance-commission", "ledger-switch")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "routing")
        three = {n: {**rows[n], "captured_at": captured_at(1)} for n in ("detection", "orchestrator", "stripe-gateway")}
        ev = {**T.staged("routing"), "services": {**three, "ledger": {"source": "image", "image_sha256": T.LEDGER_OWNER_SHA}}}
        self.assertExact("READBACK_REPLAYED:merge", self.close, "routing", ev)

    def test_stale_readback_refuses(self):
        self.begin_open("merge")
        for at, code in ((stamp(-5), "READBACK_NOT_FRESH"),        # before merge's UNKNOWN record
                         (stamp(120), "READBACK_NOT_FRESH"),        # in the future
                         ("2026-12-21T10:00:00+00", "EVIDENCE_TIMESTAMP_NOT_CANONICAL")):
            rows = T.readback()
            rows["ledger"]["captured_at"] = at
            with self.subTest(at):
                self.assertExact(code, self.close, "merge", T.merge_evidence(rows))
        rows = T.readback()
        rows["ledger"]["captured_at"] = stamp(0)  # after the begin, but older than the (shrunk) window at close
        with patch.object(sr, "CAPTURE_WINDOW", real_dt.timedelta(0)):
            self.assertExact("READBACK_NOT_FRESH", self.close, "merge", T.merge_evidence(rows))
        self.assertEqual(self.status_of("merge"), "UNKNOWN")

    def test_rows_need_a_deployment_id_and_capture_time(self):
        self.begin_open("merge")
        for key in ("deployment_id", "captured_at"):
            rows = T.readback()
            del rows["detection"][key]
            with self.subTest(key):
                self.assertExact("READBACK_SCHEMA:detection", self.close, "merge", T.merge_evidence(rows))

    def test_stale_guard_pre_check_refuses_and_leaves_the_run_open(self):
        self.history(*before("secret-commit"))
        for at in (stamp(-3600), stamp(-(31 * 60))):
            g = {**T.guard(), "captured_at": at}
            with self.subTest(at), patch.object(sr, "open_blockers", lambda n: []):
                self.assertExact("GUARD_NOT_FRESH", self.call, "begin", "secret-commit", "--evidence", self.ev(g))
        self.assertIsNone(self.status_of("secret-commit"))
        self.assertFalse(self.stopped())

    def test_guard_without_capture_time_is_malformed(self):
        self.history(*before("secret-commit"))
        g = T.guard()
        del g["captured_at"]
        with patch.object(sr, "open_blockers", lambda n: []):
            r = self.try_call("begin", "secret-commit", "--evidence", self.ev(g))
        self.assertIn("GUARD_EVIDENCE_MALFORMED", str(r))
        self.assertTrue(self.stopped())


# =========================================================================== 6. timestamps: no length gate
class TimestampsAnyLength(Exact, r4.Base):
    """rt-gremlin encoding-confusion:580."""

    LONG = "2026-12-21T10:00:00." + "0" * 31 + "+00:00:00.000000"

    def test_long_aware_instant_refuses_in_identity(self):
        self.assertGreater(len(self.LONG), 64)
        self.assertExact("EVIDENCE_TIMESTAMP_NOT_CANONICAL", sr.evidence_identity, {"measured_at": self.LONG})
        self.assertExact("EVIDENCE_TIMESTAMP_NOT_CANONICAL", sr.evidence_identity,
                         {"x": "2026-12-21T10:00:00." + "0" * 5000 + "+00:00"})

    def test_capacity_measured_at_is_canonical(self):
        self.assertExact("CAPACITY_MEASURED_AT_NOT_CANONICAL", sr.verify, "capacity",
                         {"measured_at": self.LONG, "stores": {}}, self.run, self.frozen)


# =========================================================================== 8-12. small items
class SmallItems(Exact, unittest.TestCase):

    def test_limitation_and_start_command_grammar(self):
        """rt-inquisitor :227/:274: no single quote in a limitation; a non-owner startCommand has the same grammar."""
        self.assertIsNone(fp.LIMITATION.fullmatch("it's limited"))
        self.assertIsNotNone(fp.LIMITATION.fullmatch("hobby plan, 8 GB"))
        b = T.baseline()
        svc = next(s for s in b["services"] if s["service"]["name"] not in fp.OWNERS)
        for cmd in ("FOO=bar python app.py", "python -c 'x'", 'run "a"', "x" * 400):
            svc["config"]["deploy"] = {"startCommand": cmd}
            with self.subTest(cmd[:20]):
                self.assertExact("BASELINE_VALUE:startCommand", fp.check_baseline, copy.deepcopy(b))
        svc["config"]["deploy"] = {"startCommand": "python -m app.main --port 8080"}
        fp.check_baseline(b)

    def test_railway_cli_version_is_the_whole_line(self):
        """rt-gremlin malformed-input-accepted:provision_operator.py:241."""
        cli = po.CLI.__new__(po.CLI)
        for out in ("railway 5.71.0-beta.1", "railway 5.71.0.9", "railway 6.2.0 (5.71.0 compat)", "5.71.0",
                    "railway 5.71.0\nextra"):
            with self.subTest(out), patch.object(po.CLI, "call", lambda self, a, v=None, o=out: o):
                self.assertRaises(po.Refused, cli.version)
        for out in ("railway 5.71.0", "railway 5.71.0\n"):
            with patch.object(po.CLI, "call", lambda self, a, v=None, o=out: o):
                cli.version()

    def test_commission_log_records_upper_bound(self):
        """rt-gremlin info :1863: 2/3 measured on the f5fa44b6 image code; 16 is the cap."""
        ev = T.commission()
        for hi in (17, 2 ** 63, 10 ** 30):
            bad = copy.deepcopy(ev)
            bad["passes"][1]["log_records"] = hi
            with self.subTest(hi):
                self.assertExact("COMMISSION_RESTART_PROOF", sr.commission_check, bad)
        ok = copy.deepcopy(ev)
        ok["passes"][1]["log_records"] = 16
        self.assertTrue(sr.commission_check(ok))

    def test_report_identity_is_per_mailbox(self):
        """rt-nemesis business-logic-abuse:report_delivery.py:24: one mailbox, one send, whatever the spelling."""
        report = b"<html>report</html>"
        binding_ = {"client_id": "c1", "invoice_id": "i1", "audit_id": "a1", "tenant_id": "t1", "report_id": "r1",
                    "audit_report_sha256": "a" * 64, "document_sha256": hashlib.sha256(report).hexdigest(),
                    "document_bytes": len(report)}
        keys, bodies = set(), set()
        for to in ("client@example.com", "client@Example.com", "client@EXAMPLE.COM", "client@example.com."):
            k, body = rd.freeze(binding_, report, "reports@zbestmedia.com", to)
            keys.add(k)
            bodies.add(json.loads(body)["recipient"])
        self.assertEqual(len(keys), 1)
        self.assertEqual(bodies, {"client@example.com"})
        with tempfile.TemporaryDirectory() as t:
            box = rd.Outbox.create(str(Path(t) / "o.db"))
            sends = []
            for to in ("client@example.com", "client@Example.com", "client@example.com."):
                k = box.enqueue(binding_, report, sender="reports@zbestmedia.com", recipient=to)
                box.dispatch(k, lambda key, body: sends.append(key) or {"outcome": "accepted", "message_id": "m1"})
            box.close()
        self.assertEqual(len(sends), 1)
        self.assertExact("INVALID_MAILBOX", rd.freeze, binding_, report, "reports@zbestmedia.com", "c@.")


class ImageSourceEntries(Exact, unittest.TestCase):
    """rt-inquisitor :1628, rt-counterfeit info :1628: __pycache__, a symlinked directory or an empty directory
    under the image source dirs refuses (Docker's COPY would copy them)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / "repo"
        for f in sr.image_source_files():
            (root / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sr.REPO_ROOT / f, root / f)
        self.root = root
        p = patch.object(sr, "REPO_ROOT", root)
        p.start()
        self.addCleanup(p.stop)
        sr._reset_snapshot()
        self.addCleanup(sr._reset_snapshot)

    def test_clean_copy_passes(self):
        sr.image_source_check()

    def test_extra_entries_refuse(self):
        src = self.root / "services/compliance-py/src"
        cases = []
        (src / "__pycache__").mkdir()
        (src / "__pycache__" / "planted.py").write_text("x = 1\n")
        cases.append(("IMAGE_SOURCE_DRIFT:PYCACHE", lambda: shutil.rmtree(src / "__pycache__")))
        for code, undo in cases:
            self.assertExact(code, sr.image_source_check)
            undo()
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        (other / "planted.py").write_text("x = 1\n")
        (src / "linked").symlink_to(other, target_is_directory=True)
        self.assertExact("IMAGE_SOURCE_DRIFT:SYMLINKED_DIR", sr.image_source_check)
        (src / "linked").unlink()
        (self.root / "services/compliance-py/seed/empty").mkdir()
        self.assertExact("IMAGE_SOURCE_DRIFT:EMPTY_DIR", sr.image_source_check)


if __name__ == "__main__":
    unittest.main()
