"""Gate 5 sitting runner, round 9 (eng-gate5-runner2, Dec 21 2026): regression tests for red team #9 of dc96dca0.

Red team #9 (AEGIS run runner9-dc96dca-20261222T020005Z). Threat model as in round 6: Andre's account is trusted;
honest mistakes, crashes, outages, bad provider data, the operator's own STOP and plain bugs are in scope.

Claims, worded exactly: the tests in this file fail or error on dc96dca0 (the input is accepted there, the function
or the rule does not exist there, or the outcome differs), EXCEPT the tests whose names start with
`test_positive_control_`: the round-9 positive controls (the five outside DecisionTextOnScreen) pass on dc96dca0 too
and only pin behaviour that must keep working (no regression proof). The per-test result on dc96dca0 is in
/home/claude/notes/gate5-runner2/r9/round9-tests-on-dc96dca0.log.
Round 9b: DecisionTextOnScreen was added later; its tests fail on 6266814f (the round-9 head) except its positive
control, which passes on 6266814f (/home/claude/notes/gate5-runner2/r9/round9b-tests-on-6266814f.log) and FAILS on
dc96dca0 by design (dc96dca0's D07 text, hence its fp, differs; rt-inquisitor T1).
Round 10 changed some expectations here to the round-10 rules (every row typed, framed screen, guard key names in
unparsable evidence are fatal); the claims above are about this file as it stood at 3fa06c7a.
Offline and synthetic only: no Railway, no network, no keychain (the in-memory key store is injected); the founder's
typing is simulated through the sr.read_fingerprint seam or a fake terminal.
"""

import contextlib
import errno
import io
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import report_delivery as rd  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from runner2_support import captured_at, reviewed_head  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_sitting_runner import synthetic_baseline  # noqa: E402

REAL_READ = getattr(sr, "read_fingerprint", None)  # saved before any test patches it


def live():
    return json.loads((GATE5 / "open_decisions.json").read_text())


def fp_of(row):
    return sr.sha(sr.canonical(row))[:8]


class Exact:
    def assertExact(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused, rd.Refused)) as cm:
            fn(*a, **k)
        self.assertEqual(str(cm.exception), code)

    def assertRefusedIn(self, code, fn, *a, **k):
        with self.assertRaises((sr.Refused, fp.Refused)) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))
        return str(cm.exception)


class DecisionsFile(Exact, r4.Base):
    """Run with a decisions file of the test's own (the snapshot path patched)."""

    def use_decisions(self, obj):
        f = self.root / "open_decisions.json"
        f.write_text(json.dumps(obj))
        p = patch.object(sr, "DECISIONS", f)
        p.start()
        self.addCleanup(p.stop)
        sr._reset_snapshot()


# =========================================================================== REDESIGN C: typed fingerprints
class FounderTypesFingerprints(Exact, r4.Base):
    """REDESIGN C (R9-Q1; rt-puppeteer model-output-as-authority:1588 high and :283/:279, rt-counterfeit
    evidence-forgeable:283, rt-nemesis business-logic-abuse:283, rt-usurper privilege-abused:278, rt-splitsecond
    toctou-window:592): the founder types each RESOLVED decision's fingerprint at the decisions step."""

    def begin_decisions(self, typist):
        self.history("baseline")
        with patch.object(sr, "read_fingerprint", typist):
            return self.call("begin", "decisions")

    def test_every_row_printed_and_each_resolved_row_typed(self):
        asked = []

        def typist(row_id, row_status=None):  # round 10: the prompt also names the status
            asked.append(row_id)
            return {r["id"]: fp_of(r) for r in live()["decisions"]}[row_id]

        self.assertEqual(self.begin_decisions(typist), 0)
        rows = live()["decisions"]
        self.assertEqual(asked, [r["id"] for r in rows])  # round 10 (B1): every row, whatever its status
        printed = self.out.getvalue()
        start = printed.index('{\n "decisions"')
        listing = json.JSONDecoder().raw_decode(printed[start:])[0]["decisions"]
        self.assertEqual(listing, [{"id": r["id"], "status": r["status"], "blocks": r["blocks"], "fp": fp_of(r)}
                                   for r in rows])
        rec = sr.chain_record(sr.load_chain(self.run, *sr.load_manifest(self.run)), "decisions", "PASS")
        obj = live()
        self.assertEqual(rec["facts"]["decisions_sha256"], hashlib.sha256(
            (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()).hexdigest())
        self.assertEqual(rec["facts"]["decisions"], [[r["id"], r["status"], r["blocks"]] for r in rows])
        self.assertEqual(rec["facts"]["founder_typed_fp"], {r["id"]: fp_of(r) for r in rows})
        self.assertIn("founder typed the fp of every one", rec["note"])
        self.assertIn("D14-audit-price DEFERRED (still blocks admission)", rec["note"])
        self.assertIn("D16-seo-robots-fix DEFERRED (still blocks admission)", rec["note"])

    def test_one_wrong_fingerprint_is_not_approved_and_nothing_is_recorded(self):
        def typist(row_id, row_status=None):
            right = {r["id"]: fp_of(r) for r in live()["decisions"]}[row_id]
            return right if row_id != "D10-compliance-seed" else "0" * 8
        self.assertExact("NOT_APPROVED", self.begin_decisions, typist)
        self.assertIsNone(self.status_of("decisions"))
        self.assertFalse(self.stopped())

    def test_real_terminal_rules(self):
        if REAL_READ is None:
            self.fail("no read_fingerprint")
        with patch.object(sys, "stdin", io.StringIO("x\n")):
            self.assertExact("TERMINAL_REQUIRED", REAL_READ, "D01-portal-before-writer")
        for data in (b"\xff\xfe\n", b""):
            tty = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="strict")
            tty.isatty = lambda: True
            with self.subTest(data), patch.object(sys, "stdin", tty), contextlib.redirect_stdout(io.StringIO()):
                self.assertExact("NOT_APPROVED", REAL_READ, "D01-portal-before-writer")

    def test_fingerprint_covers_the_whole_row(self):
        row = next(r for r in live()["decisions"] if r["id"] == "D10-compliance-seed")
        for k, v in (("resolution", "Approve any seed; no hash condition."), ("blocks", []), ("status", "DEFERRED"),
                     ("question", "?"), ("decided_by", "Claude")):
            self.assertNotEqual(sr.decision_fp({**row, k: v}), sr.decision_fp(row), k)

    def test_manual_close_of_decisions_asks_again(self):
        self.history("baseline")
        run, _, _, _ = sr.open_run(self.run, self.plan)
        run.append("decisions", "UNKNOWN")  # a crash right after the UNKNOWN record
        asked = []
        with patch.object(sr, "read_fingerprint", lambda i, st=None: asked.append(i) or "f" * 8):
            self.assertExact("NOT_APPROVED", self.close, "decisions")
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.status_of("decisions"), "UNKNOWN")
        with patch.object(sr, "read_fingerprint", __import__("runner2_support").fingerprint_typist()):
            self.assertEqual(self.close("decisions"), 0)

    def test_verify_without_typed_fingerprints_refuses(self):
        self.history("baseline")
        self.assertExact("DECISIONS_NOT_CONFIRMED", sr.verify, "decisions", None, self.run, self.frozen)
        self.assertExact("DECISIONS_NOT_CONFIRMED", sr.verify, "decisions", {"D01-portal-before-writer": "0" * 8},
                         self.run, self.frozen)

    def test_no_ledger_left(self):
        for name in ("FOUNDER_LEDGER", "load_founder_ledger", "parse_founder_ledger", "check_decisions_ledger"):
            self.assertFalse(hasattr(fp, name), name)
        self.assertFalse(hasattr(sr, "decisions_ledger"))
        self.assertNotIn("founder-approvals", (GATE5 / "freeze_plan.py").read_text())
        self.assertNotIn("founder-approvals", (GATE5 / "sitting_runner.py").read_text())


class DecisionSetPinned(Exact, r4.Base):
    """REDESIGN C: the decisions record pins the whole set; every later begin/close refuses DECISIONS_CHANGED."""

    def changed_history(self, mutate):
        facts = __import__("runner2_support").decisions_facts()
        mutate(facts)
        self.history("baseline", "decisions", facts={"decisions": facts})

    def test_begin_and_close_refuse_a_changed_set(self):
        for name, mutate in (("row removed", lambda f: f["decisions"].pop()),
                             ("blocks emptied", lambda f: f["decisions"][-1].__setitem__(2, [])),
                             ("other file", lambda f: f.__setitem__("decisions_sha256", "0" * 64))):
            with self.subTest(name):
                __import__("runner2_support").restart(self)
                self.changed_history(mutate)
                with patch.object(sr, "open_blockers", lambda n: []):
                    self.assertExact("DECISIONS_CHANGED", self.call, "begin", "production-branch-repoint")
        __import__("runner2_support").restart(self)
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                     facts={"decisions": {"decisions_sha256": "0" * 64, "decisions": []}})
        run, _, _, _ = sr.open_run(self.run, self.plan)
        run.append("closed-configuration", "UNKNOWN")
        self.assertExact("DECISIONS_CHANGED", self.close, "closed-configuration", {})

    def test_positive_control_unchanged_set_passes_on(self):
        """Positive control (holds on dc96dca0 too: there no set is pinned at all)."""
        self.history("baseline", "decisions")
        with patch.object(sr, "open_blockers", lambda n: []), __import__("runner2_support").before_the_merge():
            self.assertEqual(self.call("begin", "production-branch-repoint"), 0)


class DecisionRules(DecisionsFile):
    """Must-fix 4 (rt-nemesis business-logic-abuse:1590) and rt-gremlin validation-inconsistent:499."""

    def test_listed_blocker_with_empty_blocks_refuses_at_freeze_and_runner(self):
        for status in ("FOUNDER_CONFIRMATION_REQUIRED", "DEFERRED"):
            d = live()
            d["decisions"].append({"id": "D17-new-question", "status": status, "blocks": []})
            with self.subTest(status):
                self.assertExact("DECISIONS_BLOCKS_EMPTY:\"D17-new-question\":NOT_OUR_WORDS", fp.check_decisions, d)
                inputs = fp.read_inputs()
                inputs["open_decisions.json"] = json.dumps(d).encode()
                self.assertExact("DECISIONS_BLOCKS_EMPTY:\"D17-new-question\":NOT_OUR_WORDS", fp.freeze,
                                 json.dumps(synthetic_baseline()), reviewed_head(), inputs)
                self.use_decisions(d)
                self.assertExact("DECISIONS_BLOCKS_EMPTY:\"D17-new-question\":NOT_OUR_WORDS", sr.open_blockers, "admission")

    def test_note_names_every_unresolved_id_by_status(self):
        d = live()
        d["decisions"].append({"id": "D18-new-question", "status": "FOUNDER_CONFIRMATION_REQUIRED",
                               "blocks": ["admission"]})
        self.use_decisions(d)
        self.frozen["input_sha256"]["open_decisions.json"] = sr.sha((self.root / "open_decisions.json").read_bytes())
        typed = {r["id"]: fp_of(r) for r in d["decisions"]}  # round 10 (B1): every row typed
        with patch.object(sr, "check_inputs", lambda f, c: None):
            note = sr.verify("decisions", typed, self.run, self.frozen)
        # Round 10: the note names every row with its status, and what each unresolved one still blocks.
        self.assertIn("D14-audit-price DEFERRED (still blocks admission); D15-writer-railway-session RESOLVED", note)
        self.assertIn("D16-seo-robots-fix DEFERRED (still blocks admission)", note)
        self.assertIn("D18-new-question FOUNDER_CONFIRMATION_REQUIRED (still blocks admission)", note)

    def test_freeze_uses_the_strict_parser(self):
        raw = json.dumps(live())
        dup = raw.replace('"status": "DEFERRED"', '"status": "DEFERRED", "status": "RESOLVED"', 1)
        self.assertNotEqual(dup, raw)
        for data, code in ((dup.encode(), "DECISIONS_DUPLICATE_KEY"),
                           (raw.replace("RESOLVED pass", "RESOLVED\u200b pass").encode(), "DECISIONS_BAD_CHARACTER"),
                           (raw.encode()[:-3], "DECISIONS_MALFORMED"),
                           (b"\xff" + raw.encode(), "DECISIONS_NOT_UTF8"),
                           (raw.replace('"admission"', '1e999', 1).encode(), "DECISIONS_NON_FINITE_NUMBER")):
            with self.subTest(code):
                inputs = fp.read_inputs()
                inputs["open_decisions.json"] = data
                self.assertExact(code, fp.freeze, json.dumps(synthetic_baseline()), reviewed_head(), inputs)
                self.assertExact(code, fp.parse_decisions, data)

    def test_ids_unique_and_in_grammar(self):
        d = live()
        d["decisions"].append(dict(d["decisions"][0]))
        self.assertExact("DECISIONS_DUPLICATE_ID:\"D01-portal-before-writer\":NOT_OUR_WORDS", fp.check_decisions, d)
        d = live()
        d["decisions"][0]["id"] = "D01 portal"
        inputs = fp.read_inputs()
        inputs["open_decisions.json"] = json.dumps(d).encode()
        self.assertExact("DECISIONS_ID:\"D01 portal\":NOT_OUR_WORDS", fp.freeze, json.dumps(synthetic_baseline()), reviewed_head(),
                         inputs)

    def test_positive_control_ad_hoc_row_still_reports_what_it_blocks(self):
        """Positive control (holds on dc96dca0 too): the main test's rows (id DX) keep reporting OPEN_DECISIONS."""
        self.use_decisions({"decisions": [{"id": "DX", "status": "OPEN", "blocks": ["baseline"]}]})
        self.assertEqual(sr.open_blockers("baseline"), ["DX"])


# =========================================================================== 9b. full decision text on screen
class DecisionTextOnScreen(DecisionsFile):
    """Round 9b (R9-Q2, coordinator): every row's full question, resolution and decided_by are printed above its fp,
    and only printable ASCII may appear in them, so the screen shows exactly the characters that are hashed."""

    def test_full_text_printed_above_each_fp(self):
        self.history("baseline")
        with patch.object(sr, "read_fingerprint", __import__("runner2_support").fingerprint_typist()):
            self.assertEqual(self.call("begin", "decisions"), 0)
        printed = self.out.getvalue()
        for r in live()["decisions"]:
            with self.subTest(r["id"]):
                # Round 10 (B2): header lines 'decision <id>' / 'status <status>'; every text line is '  | ' + a run
                # of the text, so the field is the runs joined with single spaces (exactly, not whitespace-squashed).
                start = printed.index("decision " + r["id"] + "\nstatus " + r["status"] + "\n")
                end = printed.index("fp: " + fp_of(r), start)
                lines = printed[start:end].split("\n")
                for k in ("question", "resolution", "decided_by"):
                    if k in r:
                        i = lines.index(k + ":")
                        runs = []
                        for line in lines[i + 1:]:
                            if not line.startswith("  | "):
                                break
                            runs.append(line[4:])
                        self.assertEqual(" ".join(runs), r[k])
                self.assertTrue(all(len(line) <= 100 for line in lines))

    def test_text_outside_printable_ascii_refuses_at_freeze_and_runner(self):
        for bad in ("zero\u200bwidth", "bidi\u202eflip", "tab\there", "line\nbreak", "caf\u00e9", "del\u007f"):
            bad = bad.encode().decode("unicode_escape")
            d = live()
            next(r for r in d["decisions"] if r["id"] == "D14-audit-price")["resolution"] = "x " + bad
            with self.subTest(repr(bad)):
                inputs = fp.read_inputs()
                inputs["open_decisions.json"] = json.dumps(d).encode()
                self.assertExact("DECISIONS_TEXT_CHARACTER:\"D14-audit-price\":NOT_OUR_WORDS", fp.freeze,
                                 json.dumps(synthetic_baseline()), reviewed_head(), inputs)
                self.use_decisions(d)
                self.assertExact("DECISIONS_TEXT_CHARACTER:\"D14-audit-price\":NOT_OUR_WORDS", sr.open_blockers, "admission")

    def test_positive_control_live_texts_are_printable_ascii(self):
        """Positive control (holds on 6266814f too): every live text field is already printable ASCII, and D07's text
        is the round-14 text (corrected with Andre's approval 2026-12-22 08:37 PT; was 860d1db6)."""
        for r in live()["decisions"]:
            for k in ("question", "resolution", "decided_by"):
                self.assertTrue(all(" " <= c <= "~" for c in r.get(k, "")), (r["id"], k))
        d07 = next(r for r in live()["decisions"] if r["id"] == "D07-repo-sourced-services")
        self.assertEqual(fp_of(d07), "f391adba")  # round 15 text (was 1ce4f2e5, 860d1db6)


# =========================================================================== 1. readback: cross-service ids
class ReadbackCrossService(Exact, r4.Base):
    """rt-gremlin malformed-input-accepted:2189 (high), rt-revenant stale-state-accepted:2189 (high),
    rt-counterfeit vacuous-success-condition:2189."""

    THREE = ("detection", "orchestrator", "stripe-gateway")

    def merged(self):
        self.begin_open("merge")
        rows = T.readback()
        self.assertEqual(self.close("merge", T.merge_evidence(rows)), 0)
        return rows

    def again(self, row, svc_row):
        return {**svc_row, "deployment_id": row["deployment_id"], "captured_at": captured_at(1)}

    def test_routing_with_rotated_merge_ids_refuses(self):
        rows = self.merged()
        self.history("new-resources", "closed-configuration", "secret-provision", "secret-commit",
                     "compliance-commission", "ledger-switch")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "routing")
        fresh = T.readback(self.THREE, new=self.THREE)
        rot = {"detection": self.again(rows["orchestrator"], fresh["detection"]),
               "orchestrator": self.again(rows["stripe-gateway"], fresh["orchestrator"]),
               "stripe-gateway": self.again(rows["ledger"], fresh["stripe-gateway"])}
        ledger = T.ledger_row(deployment_id=rows["detection"]["deployment_id"])
        ev = {**T.staged("routing"), "services": {**rot, "ledger": ledger}}
        self.assertExact("READBACK_ID_OF_OTHER_SERVICE:detection:orchestrator", self.close, "routing", ev)  # round 19
        ev = {**T.staged("routing"), "services": {**fresh, "ledger": ledger}}  # only the Ledger row recycled
        self.assertExact("READBACK_ID_OF_OTHER_SERVICE:ledger:detection", self.close, "routing", ev)
        self.assertEqual(self.status_of("routing"), "UNKNOWN")

    def test_secret_commit_with_swapped_merge_ids_refuses(self):
        rows = self.merged()
        self.history("new-resources", "closed-configuration", "secret-provision")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "secret-commit", "--evidence", self.ev(T.guard()))
        new = T.readback(new=("ledger",))
        new["ledger"] = self.again(rows["orchestrator"], new["ledger"])
        new["orchestrator"] = self.again(rows["ledger"], new["orchestrator"])
        ev = {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": T.WRITER_NAMES,
              "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": new}
        self.assertExact("READBACK_ID_OF_OTHER_SERVICE:ledger:orchestrator", self.close, "secret-commit", ev)

    def test_kept_id_must_be_the_services_own(self):
        rows = self.merged()
        self.history("new-resources", "closed-configuration", "secret-provision")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "secret-commit", "--evidence", self.ev(T.guard()))
        new = T.readback(new=("ledger",))
        new["detection"] = self.again(rows["stripe-gateway"], new["detection"])  # not redeployed, wrong service's id
        ev = {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": T.WRITER_NAMES,
              "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": new}
        self.assertExact("READBACK_DEPLOYMENT_IDS_NOT_DISTINCT", self.close, "secret-commit", ev)  # round 19: the readback shows it twice


# =========================================================================== 2. guard: everything halts
class GuardHaltsOnAnything(Exact, r4.Base):
    """rt-inquisitor claim-falsified:2388 (high), rt-gremlin validation-inconsistent:2372 and info:2361,
    rt-counterfeit fail-open-check:2361."""

    def at_secret_commit(self):
        self.history(*before("secret-commit"))

    def begin_bytes(self, data):
        path = self.root / "guard.json"
        path.write_bytes(data)
        with patch.object(sr, "open_blockers", lambda n: []):
            return self.call("begin", "secret-commit", "--evidence", str(path))

    def fatal_text(self):
        g = T.guard()
        return json.dumps({**g, "railway_config_apply_used": True,
                           "compliance_deployments": [{"deployment_status": "RUNNING", "stopped_at": "listener"}]})

    def assertHalted(self):
        self.assertTrue(self.stopped())
        self.assertTrue((self.run / "STOP").exists())
        self.assertIsNone(self.status_of("secret-commit"))

    @rs.types_the_phrase()
    def test_utf16_and_utf32_fatal_facts_halt(self):
        text = self.fatal_text()
        for case, data in (("utf-16 BOM", text.encode("utf-16")), ("utf-32 BOM", text.encode("utf-32")),
                           ("utf-16-be no BOM", text.encode("utf-16-be")),
                           ("utf-16-le no BOM", text.encode("utf-16-le"))):
            with self.subTest(case):
                __import__("runner2_support").restart(self)
                self.at_secret_commit()
                self.assertExact("RAILWAY_CONFIG_APPLY_USED", self.begin_bytes, data)
                self.assertHalted()

    @rs.types_the_phrase()
    def test_undecodable_bytes_end_nothing(self):
        """Round 25 (the guard rule): a file that is no text states nothing."""
        self.at_secret_commit()
        self.assertExact("EVIDENCE_NOT_UTF8", self.begin_bytes, b"\xff\xfe\xfd" + b"\x80" * 20)
        self.assertEqual((self.stopped(), self.status_of("secret-commit")), (False, None))

    @rs.types_the_phrase()
    def test_list_valued_status_in_strictly_malformed_evidence_halts(self):
        self.at_secret_commit()
        text = json.dumps({**T.guard(), "compliance_deployments": [{"deployment_status": ["RUNNING"],
                                                                     "stopped_at": "config.load"}]})
        dup = text[:-1] + ', "railway_config_apply_used": false}'
        self.assertExact("COMPLIANCE_STARTED_PAST_CONFIG_LOAD", self.begin_bytes, dup.encode())
        self.assertHalted()

    @rs.types_the_phrase()
    def test_any_exception_in_the_guard_evaluation_is_a_plain_refusal(self):
        """Round 20: an error of the runner is no fact about production; nothing is begun and nothing passes."""
        self.at_secret_commit()
        with patch.object(sr, "guard_fatal_scan", side_effect=TypeError("boom")):
            self.assertExact("NOT_DONE:TypeError:TRY_AGAIN", self.begin_bytes, b'{"x": 1, "x": 2}')
        self.assertEqual((self.stopped(), self.status_of("secret-commit")), (False, None))
        self.assertExact("RAILWAY_CONFIG_APPLY_USED", self.begin_bytes, self.fatal_text().encode())  # the same step, judged again
        self.assertHalted()

    def test_truncated_value_spared_only_as_an_exact_prefix(self):
        """Round 22 (Q-b): the start of a harmless value is no fact, a status of a deployment that is starting too; a value the end of a LINE cuts off says nothing."""
        for text, code in (('{"compliance_deployments": [{"deployment_status": "SUCCESS', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
                           ('{"compliance_deployments": [{"deployment_status": "RUNNING', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
                           ('{"compliance_deployments": [{"deployment_status": "BUILDIN', None),
                           ('{"compliance_deployments": [{"deployment_status": "CRASHE\n', None),
                           ('{"compliance_deployments": [{"stopped_at": "config.lo\n', None),
                           ('{"railway_config_apply_used": fal\n', None),
                           ('{"compliance_deployments": [{"\\u0064eployment_status": "RUNNING', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD")):
            with self.subTest(text):
                self.assertEqual(sr.guard_fatal_scan(text.encode()), code)

    def test_positive_control_exact_prefix_of_a_stopped_status_is_not_fatal(self):
        """Positive control (holds on dc96dca0 too, for the fact layer): a capture cut inside CRASHED/FAILED/REMOVED or
        config.load is not a fact, and ends nothing (Q-b)."""
        for text in ('{"compliance_deployments": [{"deployment_status": "CRASH', '{"compliance_deployments": [{"deployment_status": "REMOVED',
                     '{"compliance_deployments": [{"deployment_status": "FAI', '{"compliance_deployments": [{"stopped_at": "config.lo',
                     '{"railway_config_apply_used": fal', '{"compliance_deployments": [{"deployment_status": '):
            with self.subTest(text):
                self.assertEqual(sr._guard_fatal_text(text), (None, True))  # round 20: (no fact, a guard's own key)
                self.assertIsNone(sr.guard_fatal_scan(text.encode()))


# =========================================================================== 3. halt robustness (blackout)
class RevokeCompletedByStop(Exact, r4.Base):
    """rt-blackout partial-write-left:2450 and :1281."""

    def stop_cmd(self):
        return self.call("stop", "--run", str(self.run), "--plan", str(self.plan))

    def closed_with_lasting_outage(self, mode):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        real = {"open": os.open, "link": os.link, "write": os.write, "fsync": os.fsync, "mkdir": os.mkdir}
        down = []

        def guard(n):
            def f(*a, **k):
                if down and (n != "open" or (len(a) > 1 and a[1] & os.O_CREAT)):
                    raise OSError(errno.ENOSPC, "No space left on device")
                return real[n](*a, **k)
            return f

        real_claim = sr.claim_held

        def claim(*a, **k):
            if mode == "diskfull":
                down.append(1)
            else:
                self.ks.down = True
            return real_claim(*a, **k)

        ks_set = {n: getattr(self.ks, n) for n in ("set_head", "set_registry", "set_stop", "get_registry")}

        def ks_guard(n):
            def f(*a, **k):
                if getattr(self.ks, "down", False):
                    raise sr.Refused("KEYSTORE_WRITE_FAILED")
                return ks_set[n](*a, **k)
            return f

        with patch.object(sr, "claim_held", claim), \
                rs.disk(**{n: guard(n) for n in real}), \
                patch.multiple(self.ks, **{n: ks_guard(n) for n in ks_set}):
            self.assertExact({"diskfull": "NOT_DONE:OSError:TRY_AGAIN", "ksdown": "KEYSTORE_WRITE_FAILED"}[mode], self.close, "baseline",
                             self.baseline)
        self.ks.down = False

    def test_an_outage_from_the_claim_on_records_nothing(self):
        """Round 20: the claims come before the commit: an outage that starts there leaves the step begun; the same close passes when
        it is over, and `stop` works as ever."""
        for mode in ("diskfull", "ksdown"):
            with self.subTest(mode):
                __import__("runner2_support").restart(self)
                self.closed_with_lasting_outage(mode)
                self.assertEqual((self.status_of("baseline"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
                self.assertEqual(self.close("baseline", self.baseline), 0)
                __import__("runner2_support").restart(self)
                self.closed_with_lasting_outage(mode)
                (self.run / "STOP").write_text("{}")
                self.assertEqual(self.stop_cmd(), 0)
                st = sr.status(self.run)
                self.assertEqual((st["chain"], st["stopped"]), ("VALID", True))
                self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_claim_marker_without_its_anchor_is_completed_by_the_retry(self):
        """The marker linked, then the registry anchor write failed and the disk filled (sweep2 fullfrom k=184..187):
        round 20: nothing was committed; the marker is this step's own, so the same close goes on from it."""
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        real_link, down = os.link, []

        def set_registry(rid, value):
            down.append(1)
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        def link(a, b):
            if down:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_link(a, b)

        with patch.object(self.ks, "set_registry", set_registry), rs.disk(link=link):
            self.assertExact("KEYSTORE_WRITE_FAILED", self.close, "baseline", self.baseline)
        self.assertEqual((self.status_of("baseline"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        self.assertEqual(self.close("baseline", self.baseline), 0)
        self.assertEqual((sr.status(self.run)["chain"], sr.status(self.run)["registry"]), ("VALID", "VALID"))

    def test_stop_record_names_the_revoke(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        run, _, _, _ = sr.open_run(self.run, self.plan)
        run.append("baseline", "STOP", note="revoke whose FAIL never landed", facts={"revoke": ["baseline"]})
        self.assertEqual(self.status_of("baseline"), "PASS")
        self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_stop_at_the_seq_of_an_anchored_intent_is_loadable_and_stop_works(self):
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        real_link, n = os.link, [0]

        def link_once(a, b):
            n[0] += Path(b).name.startswith("rec-")
            if n[0] == 1:  # the PASS record's link, after its intent was anchored; the key store goes down too
                self.ks.faults = ["fail"] * 50
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_link(a, b)

        with rs.disk(link=link_once):
            self.assertRefusedIn("STEP_FAILED_STOPPED:baseline", self.close, "baseline", self.baseline)
        self.ks.faults = []
        st = sr.status(self.run)
        self.assertTrue(st["stopped"])
        self.assertFalse(st["chain"].startswith("INVALID"), st["chain"])
        self.assertEqual(self.stop_cmd(), 0)
        st = sr.status(self.run)
        self.assertEqual((st["chain"], st["stopped"]), ("VALID", True))
        self.assertEqual(self.status_of("baseline"), "FAIL")
        self.assertEqual(self.stop_cmd(), 0)  # round 23 (N4): it refused NOTHING_TO_ANCHOR

    def test_positive_control_plain_stop_after_a_claimed_pass_keeps_it(self):
        """Positive control (holds on dc96dca0 too): a PASS whose evidence is claimed is not revoked by stop."""
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        self.assertEqual(self.close("baseline", self.baseline), 0)
        (self.run / "STOP").write_text("{}")
        self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.status_of("baseline"), "PASS")


# =========================================================================== 5. mailbox
class MailboxLetter(Exact, unittest.TestCase):
    """rt-gremlin malformed-input-accepted:28, rt-inquisitor claim-falsified:28."""

    def test_last_label_needs_a_letter(self):
        for a in ("client@example.1-2", "client@0-0.0-0", "client@10-1.2-3", "client@mail.4-04", "client@example.123"):
            with self.subTest(a):
                self.assertExact("INVALID_MAILBOX", rd.mailbox, a)

    def test_positive_control_real_hostnames_pass(self):
        """Positive control (holds on dc96dca0 too)."""
        for a in ("client@example.com", "client@mail.example.co", "client@x1.io", "client@example.a1"):
            with self.subTest(a):
                self.assertEqual(rd.mailbox(a), a)


# =========================================================================== 6. docs
class Docs(unittest.TestCase):
    """rt-inquisitor info checklist:234/:181, rt-counterfeit info (routing Ledger row), stale ledger text."""

    def test_checklist_matches_the_code(self):
        text = (TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertNotIn("founder-approvals.jsonl", text.split("## Round 9")[-1])
        self.assertIn("25 steps", text)
        self.assertIn("## Round 9", text)
        self.assertNotIn("22 steps", text)
        self.assertIn("deployment_id", text)


if __name__ == "__main__":
    unittest.main()
