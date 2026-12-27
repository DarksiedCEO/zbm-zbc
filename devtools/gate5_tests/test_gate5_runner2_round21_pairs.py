"""Round 21, item B (J2, J24): two files of one step show the same production; and a deployment runs a step's change only if it was made after
the COMMIT the close file gives, not merely after the begin. Synthetic data only."""
import contextlib
import copy
import datetime as dt
import io
import json
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_evidence as r18e  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402

refused, stamp, svc, when = r18e.refused, run20.stamp, run20.svc, run20.when
STEPS = landed.STEPS
WORDS = sorted(run20.STATUS)
US = dt.timedelta(microseconds=1)
COMMITTED = ("closed-configuration", "secret-commit", "compliance-commission", "routing", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance",
             "owner-activation:finance", "owner-activation:seo", "control-activation", "portal")
DISAGREE = "GUARD_AND_EXPORT_DISAGREE:%s:READ_BOTH_AGAIN"


def compliance(export):
    return svc(export, "compliance")


class SameCompliance(unittest.TestCase):
    """The rule itself, on every pair of words."""

    def export(self, status, names=("PORT",), staged=()):
        ld = status and {"id": "x", "at": "2026-12-24T00:00:00Z", "status": status}
        return {"services": [{"service": {"name": "compliance"}, "latestDeployment": ld, "variableNames": list(names), "stagedChanges": list(staged)}]}

    def guard(self, *words, names=("PORT",)):
        return {"compliance_deployments": [{"deployment_status": w, "stopped_at": "config.load"} for w in words], "compliance_variable_names": list(names),
                "captured_at": "2026-12-24T01:00:00Z"}

    def test_every_word_against_every_word(self):
        n = 0
        for a in (None, *WORDS):
            for b in (None, *WORDS):
                got = refused(sr.same_compliance, self.guard(*(b,) if b else ()), self.export(a))
                self.assertEqual(got, None if a == b else DISAGREE % "status", (a, b))
                n += 1
        self.assertEqual(n, 14 * 14)
        self.assertIsNone(refused(sr.same_compliance, self.guard("REMOVED", "CRASHED"), self.export("CRASHED")))  # its earlier deployments beside it

    def test_the_names(self):
        for guard, live, staged, ok in ((("A", "B"), ("A", "B"), (), True), (("A",), ("A", "B"), (), False), (("A", "B", "C"), ("A", "B"), (), False),
                                        (("A",), ("A",), ("C",), True), (("A", "C"), ("A",), ("C",), True), (("A", "C"), ("A",), ("C", "D"), False),
                                        (("A", "RAILWAY_X"), ("A",), (), True), (("A",), ("A", "RAILWAY_X"), (), True)):
            got = refused(sr.same_compliance, self.guard("CRASHED", names=guard), self.export("CRASHED", live, staged))
            self.assertEqual(got, None if ok else DISAGREE % "names", (guard, live, staged))

    def test_both_values_are_shown(self):
        with self.assertRaises(sr.Refused) as c:
            sr.same_compliance(self.guard("CRASHED"), self.export("SUCCESS"))
        self.assertEqual(c.exception.more[0], {"compliance": "status", "in_the_export": "SUCCESS", "in_the_guard": ["CRASHED"]})
        with self.assertRaises(sr.Refused) as c:
            sr.same_compliance(self.guard("CRASHED", names=("A", "X")), self.export("CRASHED", ("A", "B")))
        self.assertEqual(c.exception.more[0], {"compliance": "names", "only_in_the_export": ['"B":NOT_OUR_WORDS'], "only_in_the_guard": ['"X":NOT_OUR_WORDS']})


class SecretCommit(r18e.Base):
    def test_a_guard_older_than_the_export(self):
        """J24 (rt-puppeteer): Compliance runs in the export; the guard still shows the crash of before. Both files passed alone."""
        g, e = self.files(change=lambda e: compliance(e)["latestDeployment"].update(status="SUCCESS"))
        self.assertEqual(self.begin(self.ev(g), self.ev(e)), "COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN")  # round 25: said before the two are compared
        self.assertIsNone(self.status_of("secret-commit"))
        self.assertFalse(sr.status(self.run)["stopped"])
        g, e = self.files()
        g["compliance_deployments"] = []
        self.assertEqual(self.begin(self.ev(g), self.ev(e)), DISAGREE % "status")
        g, e = self.files()
        self.assertEqual(self.begin(self.ev({**g, "compliance_variable_names": g["compliance_variable_names"][1:]}), self.ev(e)).split(":")[0], "GUARD_AND_EXPORT_DISAGREE")
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))  # the files that were refused are not used up by it


class Commission(landed.Landed):
    test_every_operator_step = test_decisions = None

    def test_the_second_file(self):
        """The begin of the one-shot takes the export too: a running Compliance, a forgotten row, drift since secret-commit."""
        step = "compliance-commission"
        self.history(*STEPS[:STEPS.index(step)])
        guard = {**T.commission_guard(), "compliance_variable_names": rs.guard_names(self.run, self.frozen)}
        export = lambda: rs.commission_export(self.frozen, self.run)  # noqa: E731

        def begin(g, e, *change):
            for c in change:
                c(e)
            argv = ["begin", step, "--run", str(self.run), "--plan", str(self.plan), "--evidence", self.ev(g)] + (["--production-export", self.ev(e)] if e else [])
            with contextlib.redirect_stdout(self.out):
                return refused(sr.main, argv)
        staged = lambda *names: lambda e: (compliance(e).update(stagedChanges=list(names), staged=True), e["environment"].update(staged=True))  # noqa: E731
        for g, e, change, code in (
                (guard, None, (), "COMMISSION_EXPORT_REQUIRED"),
                (guard, export(), (lambda e: compliance(e)["latestDeployment"].update(status="SUCCESS"),), "COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN"),
                (guard, export(), (lambda e: compliance(e)["latestDeployment"].update(status="FAILED", log_ends_at="config.load"),), DISAGREE % "status"),
                ({**guard, "compliance_deployments": []}, export(), (), DISAGREE % "status"),
                (guard, export(), (lambda e: svc(e, "seo")["variableNames"].append("X_Y"),), "COMMISSION_DRIFT:seo:names-extra:\"X_Y\":NOT_OUR_WORDS"),
                (guard, export(), (lambda e: compliance(e)["variableNames"].append("LEDGER_SERVICE_URL"),), "THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT:compliance-commission"),
                (guard, export(), (staged("OTHER_NAME"),), "STAGED_CHANGES_PRESENT"),
                (guard, {**export(), "captured_at": "2026-12-01T00:00:00Z"}, (), None)):
            got = begin(g, e, *change)
            self.assertIsNotNone(got) if code is None else self.assertIn(code, got)
            self.assertEqual((self.status_of(step), sr.status(self.run)["stopped"]), (None, False), code)
        self.assertIsNone(begin(guard, export(), staged("LEDGER_SERVICE_URL")))  # listed as staged, or not at all (the honest walks)


class Walked(run20.Base):
    def test_compliance_does_not_run_before_its_commissioning(self):
        for word, state in run20.STATUS.items():
            ev, run, now = self.at("closed-configuration", "staged")
            compliance(ev["converged_export"])["latestDeployment"]["status"] = word
            want = "COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN" if word in ("SUCCESS", "SLEEPING") else \
                "COMPLIANCE_HAS_NOT_ENDED_ITS_START:%s:WAIT_AND_EXPORT_AGAIN" % word if state == "wait" else \
                "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:%s:LOOK_AT_ITS_LOG" % word if word != "CRASHED" else None  # round 23: it stopped nowhere yet; or the word does not say where
            self.assertEqual(self.verify("closed-configuration", "staged", ev, run, now), want, (word, state))

    def commit_of(self, run, step):
        return next(r["facts"]["committed_at"] for r in run.chain if (r["step"], r["status"]) == (step, "PASS"))

    def test_the_end_state_asks_for_a_deployment_after_the_last_commit(self):
        """J2: made after the begin of the step and before its commit, for each of the twelve services: 1 microsecond decides."""
        for name, step in run20.LAST.items():
            for late, code in ((-US, "NOT_DEPLOYED_SINCE:%s:%s" % (step, name)), (US, None)):  # at the very instant: a copied time (round 25)
                ev, run, now = self.at("capacity", "capacity")
                at = when(self.commit_of(run, step))
                self.assertGreater(at, self.begun(run, step))
                chain = copy.deepcopy(run.chain[:])  # what the closes in between showed of that service is not this test's question
                for r in chain:
                    ((r["facts"] or {}).get("ids") or {}).get("deployment", {}).pop(name, None)
                run = copy.copy(run)
                run.chain = sr.Chain(chain, "0" * 64, False)
                self.deploy(ev, name, self.new(at + late))
                self.assertEqual(self.verify("capacity", "capacity", ev, run, now), code, (name, step))

    def test_a_pass_without_the_instant_assumes_nothing(self):
        for step in (*[s for s in COMMITTED if s != "secret-commit"], "schedule-activation"):  # secret-commit: here nothing was staged (round22_time)
            ev, run, now = self.at("capacity", "capacity")
            run = copy.copy(run)
            run.chain = sr.Chain([{**r, "facts": {k: v for k, v in (r["facts"] or {}).items() if k != "committed_at"}} if r["step"] == step else r for r in run.chain], "0" * 64, False)
            self.assertIn("COMMITTED_AT_NOT_RECORDED:" + step, self.verify("capacity", "capacity", ev, run, now) or "")

    def test_the_steps_own_close_asks_the_same(self):
        for step, kind, rows, code in (("closed-configuration", "staged", run20.SEVEN, "NOT_DEPLOYED_SINCE:closed-configuration:"),
                                       ("secret-commit", "secret_commit", ("ledger",), "DEPLOYMENT_NOT_AFTER_THE_COMMIT:"),
                                       ("routing", "routing", ("detection", "orchestrator", "stripe-gateway"), "DEPLOYMENT_NOT_AFTER_THE_COMMIT:")):
            for name in rows:
                for late, want in ((-US, code + name), (dt.timedelta(0), "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:" + name), (US, None)):
                    ev, run, now = self.at(step, kind)
                    at = stamp(when(ev["committed_at"]) + late)
                    if kind == "staged":
                        svc(ev["converged_export"], name)["latestDeployment"].update(id=str(uuid.uuid4()), at=at)
                        if name in ev["own_start_commands"]["services"]:  # its page was read too (round 28)
                            ev["own_start_commands"]["services"][name]["deployment_id"] = svc(ev["converged_export"], name)["latestDeployment"]["id"]
                    else:
                        ev["services"][name].update(deployment_id=str(uuid.uuid4()), deployment_created_at=at)
                    self.assertEqual(self.verify(step, kind, ev, run, now), want, (step, name))

    def test_the_ledger_at_routing_only_after_the_begin(self):
        """ledger-switch committed its change; routing only deploys it, before or after its own commit."""
        for late, want in ((dt.timedelta(0), "DEPLOYMENT_NOT_AFTER_BEGIN:ledger"), (US, None)):
            ev, run, now = self.at("routing", "routing")
            self.assertGreater(when(ev["committed_at"]), self.begun(run, "routing") + US)
            ev["services"]["ledger"].update(deployment_id=str(uuid.uuid4()), deployment_created_at=stamp(self.begun(run, "routing") + late))
            self.assertEqual(self.verify("routing", "routing", ev, run, now), want)

    def test_when_it_can_have_been(self):
        for step in COMMITTED:
            kind = next(k for s, k, ev, _, _ in self.seen if s == step and "committed_at" in ev)
            ev, run, now = self.at(step, kind)
            begun = self.begun(run, step)
            reads = [ev[k] for k in ("captured_at", "start_command_captured_at", "live_names_captured_at") if k in ev]
            reads += [r["captured_at"] for r in (*ev.get("services", {}).values(), *ev.get("supervisor_logs", {}).values())] + [ev[k]["captured_at"] for k in ("converged_values", "converged_export") if k in ev]
            read = min(map(when, reads), default=now + dt.timedelta(seconds=60))
            for at, code in ((begun, "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), (begun + US, None), (read, "any"), (read + US, "COMMITTED_AT_AFTER_THE_READBACK")):
                got = self.verify(step, kind, {**ev, "committed_at": stamp(at)}, run, now)
                if code == "any":  # as late as the readback: then nothing was deployed after it, where this close shows deployments
                    self.assertIn((got or "").split(":")[0], ("", "NOT_DEPLOYED_SINCE", "DEPLOYMENT_NOT_AFTER_THE_COMMIT", "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT"), step)
                else:
                    self.assertEqual(got, code, (step, at))

    def test_the_closed_keys_of_each_kind_are_as_before(self):
        """Only the close command asks for it (the checks of a kind take a file without it); a step without a commit of its own refuses the key."""
        for step, kind, ev, run, now in self.seen:
            if step in COMMITTED and "committed_at" in ev:
                self.assertIn(self.verify(step, kind, {k: v for k, v in copy.deepcopy(ev).items() if k != "committed_at"}, run, now), (None,))
            elif type(ev) is dict and "environment" not in ev and kind != "decisions":
                self.assertNotIn("committed_at", ev)
                self.assertIsNotNone(self.verify(step, kind, {**copy.deepcopy(ev), "committed_at": stamp(now)}, run, now), (step, kind))

    def test_each_pair_of_things_in_one_step(self):
        """The sweep of the plan: what a step takes twice is compared; one of the two changed alone refuses."""
        def without(key, i=0):
            return lambda ev: ev[key].pop(i)
        roles = sr.chain_record(self.at("closed-configuration", "staged")[1].chain, "closed-configuration", "UNKNOWN")["facts"]["converge_roles"]
        for step, kind, change, code in (
                ("closed-configuration", "staged", lambda ev: ev["staged_services"].remove(roles[0]), "CONVERGE_STAGED_MISSING:"),
                ("closed-configuration", "staged", lambda ev: ev["converged_values"]["roles"]["observer"].update(BACKUP_FIRST_DUE_UTC_SECONDS="1"), "CONVERGE_FIRST_DUE_NOT_READ_BACK"),
                ("secret-commit", "secret_commit", without("staged_services"), "SECRET_COMMIT_"), ("secret-commit", "secret_commit", without("staged_names"), "SECRET_COMMIT_NAMES"),
                ("secret-commit", "secret_commit", lambda ev: ev["live_variable_names"]["ledger"].pop(), "SECRET_COMMIT_LIVE_NAMES:ledger"),
                ("secret-commit", "secret_commit", lambda ev: ev["services"].pop("ledger"), "READBACK_SERVICE_SET"),
                ("routing", "routing", without("staged_services"), "STAGED_SERVICES_NOT_FROZEN_PHASE"), ("routing", "routing", lambda ev: ev["services"].pop("ledger"), "READBACK_SERVICE_SET")):
            ev, run, now = self.at(step, kind)
            change(ev)
            self.assertIn(code, self.verify(step, kind, ev, run, now) or "accepted", (step, code))
        ev, run, now = self.at("secret-provision", "inventory")
        honest = sr.Rehearsal(self.frozen, run, now)
        honest.state = sr.expected_after("closed-configuration", self.frozen, sr.run_facts(run))
        binding = honest.binding(ev)
        self.assertIsNone(refused(sr.binding_check, run, binding, inventory=ev))
        b = json.loads(binding)
        b["services"]["ledger"]["id"] = str(uuid.uuid4())
        self.assertRegex(refused(sr.binding_check, run, json.dumps(b).encode(), inventory=ev) or "", "^BINDING_")


class TheInstantAPersonTypes(landed.Landed):
    test_every_operator_step = test_decisions = None

    def test_the_forms(self):
        for text, want in (("2026-12-24T22:05:30Z", "2026-12-24T22:05:30.000000Z"), ("2026-12-24T14:05:30-08:00", "2026-12-24T22:05:30.000000Z"),
                           ("2026-12-24 14:05:30 -0800", "2026-12-24T22:05:30.000000Z"), (" 2026-12-24t22:05:30.5z ", "2026-12-24T22:05:30.500000Z"),
                           ("2026-12-24 22:05:30,25 UTC", "2026-12-24T22:05:30.250000Z"), ("2026-12-24 22:05:00 UTC", "2026-12-24T22:05:00.000000Z"),
                           ("2026-12-24 9:05:30Z", "2026-12-24T09:05:30.000000Z")):
            self.assertEqual(sr.typed_instant(text), want)
        for text in ("2026-12-24T22:05:30", "14:05", "2026-13-24T22:05:30Z", "2026-12-24T25:05:30Z", "yesterday", "", None, 5, "2026-12-24", "24.12.2026 14:05:30Z"):
            with self.assertRaises(sr.Refused) as c:
                sr.typed_instant(text)
            self.assertEqual(str(c.exception), "COMMITTED_AT_NOT_READ")
            for said in ("just BEFORE you approved the last commit", "the time zone", "activity of the production environment on Railway"):
                self.assertIn(said, c.exception.more[0]["how"])

    def test_without_the_seconds(self):
        """Round 22 (K14, rt-gremlin): it was read as the first second of the minute, so a deployment 20 seconds before the commit passed."""
        for text in ("2026-12-24T22:05Z", "2026-12-24 14:05 -08:00", "2026-12-24 22:05 UTC"):
            with self.assertRaises(sr.Refused) as c:
                sr.typed_instant(text)
            self.assertEqual(str(c.exception), "COMMITTED_AT_NEEDS_THE_SECONDS")
            self.assertNotIn(":59", c.exception.more[0]["how"])  # round 27 (rt-counterfeit R26-CF2): a made-up second is the time of no deployment, so it hid a copied one
            self.assertIn("do not make them up", c.exception.more[0]["how"])

    def test_before_the_commit_the_screen_and_status_name_it(self):
        self.assertEqual(set(sr.COMMITTED_STEPS), set(COMMITTED))
        for step in ("portal", "ledger-switch"):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index(step)])
            self.out = io.StringIO()
            self.call("begin", step)
            shown = [self.out.getvalue()]
            shown.append(json.dumps(sr.status(self.run)["open_step"]))
            for text in shown:
                self.assertEqual("note the time now, before you approve the last commit of this step: the close file needs it. committed_at" in text, step == "portal")

    def test_the_real_close(self):
        self.history(*STEPS[:STEPS.index("portal")])
        self.call("begin", "portal")
        begun = sr.chain_record(sr.open_run(self.run, self.plan)[0].chain, "portal", "UNKNOWN")["at"]

        def close(**more):
            export = rs.close_export(self.frozen, self.run, "portal", {"committed_at": stamp(when(begun) + dt.timedelta(milliseconds=1))})
            with patch.object(rs, "with_converge_evidence", lambda argv, *a: [*argv, "--production-export", self.ev(export)]):  # the file as the operator wrote it
                return refused(self.close, "portal", {**rs.att("portal"), **more})
        for given, code in (({}, "COMMITTED_AT_REQUIRED"), ({"committed_at": "at noon"}, "COMMITTED_AT_NOT_READ"), ({"committed_at": None}, "COMMITTED_AT_NOT_READ"),
                            ({"committed_at": "2026-12-01 10:00:00Z"}, "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ({"committed_at": "2036-12-01 10:00:00Z"}, "COMMITTED_AT_AFTER_THE_READBACK")):
            self.assertEqual(close(**given), code)
            self.assertEqual((self.status_of("portal"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        at = when(begun) + dt.timedelta(milliseconds=1)
        self.assertIsNone(close(committed_at=at.strftime("%Y-%m-%d %H:%M:%S,%f UTC")))
        r = sr.chain_record(sr.open_run(self.run, self.plan)[0].chain, "portal", "PASS")
        self.assertEqual(r["facts"]["committed_at"], stamp(at) if stamp(at).count(".") else at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        self.assertIn("committed at " + r["facts"]["committed_at"], r["note"])


if __name__ == "__main__":
    unittest.main()
