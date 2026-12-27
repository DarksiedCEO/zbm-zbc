"""Round 20 (brief gate5-runner2-round20.md, addendum 1, H1 H4 H5): which services must RUN a step's change and what proves it; a
deployment is never later than the export that shows it and never older than one the run has seen; the images before the repoint come
from a file of their own; every form a later step needs is demanded before the repoint. The honest evidence is the rehearsal's own
walk; every wrong value and every expected refusal is written here. Synthetic data only."""
import ast
import copy
import datetime as dt
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import oracle_facts as O  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round19_end as r19e  # noqa: E402
import test_gate5_runner2_round19_ids as r19  # noqa: E402
from table_pins import K  # noqa: E402

refused, stamp, svc = r13.refused, r19.stamp, r13.svc
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
SEVEN = ("backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo")
US = dt.timedelta(microseconds=1)

# step -> the services its own close must show deployed by it. Every other changed service: at the end state.
MUST_RUN = {"production-branch-repoint": (), "closed-configuration": SEVEN, "secret-commit": ("ledger",), "compliance-commission": (), "ledger-switch": (),
            "routing": FOUR, "owner-limits": (), "owner-activation:ledger": (), "owner-activation:legal": (), "owner-activation:compliance": (),
            "owner-activation:finance": (), "owner-activation:seo": (), "control-activation": (), "crash-notification": ("backup-trigger",),
            "schedule-activation": (), "portal": ()}
# service -> the last step that changes it: the deployment the end state shows was created after the begin of that step.
LAST = {"detection": "routing", "orchestrator": "routing", "stripe-gateway": "routing", "ledger": "owner-activation:ledger", "legal": "owner-activation:legal",
        "compliance": "owner-activation:compliance", "finance": "owner-activation:finance", "seo": "owner-activation:seo", "coordinator": "control-activation",
        "observer": "control-activation", "backup-trigger": "schedule-activation", "client-portal": "portal"}
STATUS = {  # every word of Railway's list -> may a service end the sitting with it; if not, what the refusal tells the operator to do
    "SUCCESS": None, "SLEEPING": "down", "FAILED": "down", "CRASHED": "down", "REMOVED": "down", "SKIPPED": "down", "NEEDS_APPROVAL": "down",
    "BUILDING": "wait", "DEPLOYING": "wait", "INITIALIZING": "wait", "QUEUED": "wait", "WAITING": "wait", "REMOVING": "wait"}
SAID = {None: None, "down": "SERVICE_NOT_RUNNING:%s:%s:REDEPLOY_AND_EXPORT_AGAIN", "wait": "SERVICE_NOT_RUNNING_YET:%s:%s:WAIT_AND_EXPORT_AGAIN"}
EXPORTS = {("new-resources", "adopt"), ("closed-configuration", "converge"), ("closed-configuration", "staged"), ("secret-provision", "inventory"),
           ("secret-commit", "writer_export"), ("compliance-commission", "commission_export"), ("capacity", "capacity")}


PROVES = {("closed-configuration", "staged"), ("capacity", "capacity")}  # the exports that must show a step's own deployments


def when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def export_of(ev):
    return ev if "environment" in ev else next(v for v in ev.values() if type(v) is dict and "environment" in v)


class Base(r19.Walk):
    def deploy(self, ev, name, deployment):
        svc(export_of(ev), name)["latestDeployment"] = deployment
        if name in ev.get("own_start_commands", {}).get("services", ()):  # its page was read too (round 28)
            ev["own_start_commands"]["services"][name]["deployment_id"] = (deployment or {}).get("id")
        return ev

    def new(self, at, status="SUCCESS"):
        return {"id": str(uuid.uuid4()), "at": at if type(at) is str else stamp(at), "status": status}

    def newest(self, run, name):
        seen = self.last(run, name)
        return max(seen, key=lambda x: when(x[2])) if seen else None

    def note(self, step, kind, change=lambda ev: None):
        ev, run, now = self.at(step, kind)
        change(ev)
        with rs.before_the_merge():
            return (*sr.verify_facts(kind, ev, run.d, self.frozen, step=step, ctx=run, now=now), ev)


class StepTable(Base):
    def test_every_step_that_changes_a_service_is_in_the_table(self):
        """By the oracle's literal operations: the services a step changes, and which of them its own close must show deployed."""
        run = self.at("capacity", "capacity")[1]
        by_phase = {ph: {o[1] for o in ops if o[0] != "create_volume"} - {None} for ph, ops in O.OPERATIONS.items()}
        want = {**{s: by_phase.get(s) for s in MUST_RUN}, **{s: {s.split(":")[1]} for s in MUST_RUN if ":" in s},
                "secret-commit": {n.split(".")[0] for n in O.REHEARSED_WRITES}, "crash-notification": {"backup-trigger"}, "portal": {"client-portal"}}
        for step, services in MUST_RUN.items():
            self.assertEqual(sr.services_changed(self.frozen, run, step), want[step], step)
            self.assertEqual(sr.must_run(step, want[step]), sorted(services), step)
        self.assertEqual(set(K.sitting_runner.STEP_CHANGES), set(MUST_RUN))
        others = {s["name"] for s in K.sitting_runner.STEPS} - set(MUST_RUN)
        self.assertEqual(others, {"baseline", "decisions", "merge", "new-resources", "secret-provision", "backup-proof", "schedule-removal", "capacity",
                                  "admission"})  # these change no service (the writer's names are committed at secret-commit)

    def test_an_honest_sitting_satisfies_it_and_its_text_says_so(self):
        """Every step in its real order: the last one that changes a service, and that this step tells the operator to deploy it."""
        ev, run, now = self.at("capacity", "capacity")
        self.assertEqual({n: step for n, (step, _) in sr.last_changes(self.frozen, run).items()}, LAST)
        self.assertEqual(set(LAST), {s["service"]["name"] for s in ev["end_state_export"]["services"]})
        self.assertIsNone(self.verify("capacity", "capacity", ev, run, now))
        texts = {s["name"]: " ".join(s["actions"]).lower() for s in K.sitting_runner.STEPS}
        for name, step in LAST.items():
            self.assertRegex(texts[step], r"\b(re)?deploy", (name, step))
            self.assertGreater(when(svc(ev["end_state_export"], name)["latestDeployment"]["at"]), self.begun(run, step))
        order = [s["name"] for s in K.sitting_runner.STEPS]
        for step, services in {"ledger-switch": ("compliance", "ledger"), "owner-limits": ("finance", "ledger", "legal", "seo")}.items():
            for n in services:  # only staged there: a later step deploys it
                self.assertGreater(order.index(LAST[n]), order.index(step))


class EndState(Base):
    """rt-counterfeit end_state_never_deployed.py: SITTING1_COMPLETE with the portal never deployed and eleven services rolled back."""

    def refusal(self, ev, run, now):
        return self.verify("capacity", "capacity", ev, run, now)

    def test_a_service_that_never_ran_its_last_change(self):
        for name, step in LAST.items():
            for how in ("none", "seen before", "at the begin", "after the begin"):
                ev, run, now = self.at("capacity", "capacity")
                begun, newest = when(sr.chain_facts(run.chain, step)["committed_at"]), self.newest(run, name)  # round 21: since the commit
                since = max(begun, when(newest[2])) if newest else begun
                if how == "none":
                    want = "NOT_DEPLOYED:%s:%s" % (name, step)
                    self.deploy(ev, name, None)
                elif how == "seen before" and newest and when(newest[2]) < begun:
                    self.deploy(ev, name, {"id": newest[1], "at": newest[2], "status": "SUCCESS"})
                    want = "NOT_DEPLOYED_SINCE:%s:%s" % (step, name)
                elif how == "at the begin" and since == begun:
                    self.deploy(ev, name, self.new(begun - US))  # the very time of the commit: a copied one (round 25)
                    want = "NOT_DEPLOYED_SINCE:%s:%s" % (step, name)
                else:
                    self.deploy(ev, name, self.new(since + US))
                    want = None
                with self.subTest(name=name, how=how):
                    self.assertEqual(self.refusal(ev, run, now), want)

    def test_all_of_them_as_the_red_team_had_it(self):
        ev, run, now = self.at("capacity", "capacity")
        base = self.at("baseline", "baseline")[0]
        for s in ev["end_state_export"]["services"]:
            s["latestDeployment"] = svc(base, s["service"]["name"])["latestDeployment"]
        self.assertRegex(self.refusal(ev, run, now), "^NOT_DEPLOYED_SINCE:closed-configuration:|^NOT_DEPLOYED_SINCE:schedule-activation:backup-trigger$")

    def test_the_status_railway_shows(self):
        for word, end in STATUS.items():
            for name in ("legal", "client-portal"):
                ev, run, now = self.at("capacity", "capacity")
                svc(ev["end_state_export"], name)["latestDeployment"]["status"] = word
                self.assertEqual(self.refusal(ev, run, now), end and SAID[end] % (name, word))
        self.assertEqual({w: "wait" if s == "passing" else None if s == "running" else "down" for w, s in K.freeze_plan.DEPLOYMENT_STATUSES.items()}, STATUS)

    def test_asleep_is_running_only_where_app_sleeping_is_on(self):
        ev = self.at("capacity", "capacity")[0]["end_state_export"]
        for on, want in ((True, None), (False, "down"), (None, "down")):
            svc(ev, "legal")["config"]["deploy"]["sleepApplication"] = on
            self.assertEqual(refused(sr.runs_now, ev, "legal", "SLEEPING"), want and SAID[want] % ("legal", "SLEEPING"))

    def test_a_word_nobody_listed_refuses_by_name_from_the_first_export_on(self):
        for step, kind in (("baseline", "baseline"), *sorted(EXPORTS)):
            ev, run, now = self.at(step, kind)
            svc(export_of(ev), "legal")["latestDeployment"]["status"] = "COMPLETED"
            self.assertEqual(self.verify(step, kind, ev, run, now), "DEPLOYMENT_STATUS_NOT_KNOWN:legal:\"COMPLETED\":ASK_THE_COORDINATOR", (step, kind))
        b, _ = rs.live_shape_export("sitting", captured="2026-12-22T18:00:00Z")
        svc(b, "legal")["latestDeployment"]["status"] = "COMPLETED"
        self.assertEqual(refused(fp.check_baseline, b, "sitting"), "DEPLOYMENT_STATUS_NOT_KNOWN:legal:\"COMPLETED\":ASK_THE_COORDINATOR")

    def test_the_service_that_is_crashed_on_purpose(self):
        """crash-notification makes a deployment of backup-trigger crash; schedule-activation, the next step, deploys it again, so the
        honest sitting needs no other redeploy. Left as it crashed, the end state names it."""
        ev, run, now = self.at("capacity", "capacity")
        crash = self.at("crash-notification", "crash")[0]
        self.assertEqual((crash["service"], crash["deployment_status"]), ("backup-trigger", "CRASHED"))
        self.assertIn("Then wait two minutes, because the clock of your Mac may be ahead, and press Deploy for these staged changes (round 20): the latest deployment of backup-trigger is the one that crashed", " ".join(next(s["actions"] for s in K.sitting_runner.STEPS if s["name"] == "schedule-activation")))
        self.assertIsNone(self.refusal(ev, run, now))
        self.deploy(ev, "backup-trigger", {"id": crash["deployment_id"], "at": crash["deployment_created_at"], "status": "CRASHED"})
        self.assertEqual(self.refusal(ev, run, now), "NOT_DEPLOYED_SINCE:schedule-activation:backup-trigger")

    def test_the_way_out_is_a_redeploy_and_a_fresh_export(self):
        ev, run, now = self.at("capacity", "capacity")
        old = next(x for x in self.last(run, "observer") if x[0] == "owner-activation:seo")  # what ran before control-activation
        self.deploy(ev, "observer", {"id": old[1], "at": old[2], "status": "SUCCESS"})
        self.assertEqual(self.refusal(ev, run, now), "NOT_DEPLOYED_SINCE:control-activation:observer")
        self.deploy(ev, "observer", self.new(ev["end_state_export"]["captured_at"]))
        self.assertIsNone(self.refusal(ev, run, now))

    def test_the_note_says_what_was_compared(self):
        note = self.note("capacity", "capacity")[0]
        self.assertIn("each service runs a deployment created after the last step that changed it began: ", note)
        for name, step in LAST.items():
            self.assertIn("%s (%s, SUCCESS)" % (name, step), note)


class Converged(Base):
    """rt-counterfeit pass_note_fresh.py: "converged" with none of the seven staged services deployed."""

    def test_each_staged_service_must_have_been_deployed_by_the_step(self):
        begun = self.begun(self.at("closed-configuration", "staged")[1], "closed-configuration")
        for name in SEVEN:
            for what in (None, *[self.new(t, "CRASHED" if name == "compliance" else "SUCCESS") for t in (begun, begun + US)], self.new(begun + US, "CRASHED")):
                ev, run, now = self.at("closed-configuration", "staged")
                ev.pop("committed_at")  # the begin alone; the commit: test_gate5_runner2_round21_pairs
                gone = "NOT_DEPLOYED:%s:closed-configuration" % name
                late = what and when(what["at"]) > begun  # CRASHED: Compliance stops at config.load by design here: shown, not refused
                ended = "SERVICE_NOT_RUNNING:%s:CRASHED:REDEPLOY_AND_EXPORT_AGAIN" % name if late and what["status"] == "CRASHED" and name in ("legal", "finance", "seo") else None  # round 30: measured, these three run here
                with self.subTest(name=name, what=str(what)[-60:]):
                    self.assertEqual(self.verify("closed-configuration", "staged", self.deploy(ev, name, what), run, now),
                                     gone if what is None else ended if late else "NOT_DEPLOYED_SINCE:closed-configuration:" + name)

    def test_the_note_names_each_with_its_status(self):
        note = self.note("closed-configuration", "staged", lambda ev: svc(ev["converged_export"], "compliance")["latestDeployment"].update(status="CRASHED"))[0]
        self.assertIn("in the export of this close, deployed by this step and as it must stand now: " + ", ".join(
            n + (" (CRASHED, which is no proof that it works: it cannot run yet)" if n == "compliance" else " (SUCCESS)") for n in SEVEN), note)

    def test_the_commit_of_the_names_says_which_it_did_not_see_deployed(self):
        note = self.note("secret-commit", "secret_commit")[0]
        self.assertIn("deployed after this step began: ledger; not required to redeploy: detection,orchestrator,stripe-gateway; "
                      "written but not shown here (shown at capacity): ", note)
        self.assertNotIn("fresh deployment ids", note)


class EveryExport(Base):
    """rt-nemesis future_at.py, rt-revenant p1 and p2: in every export a sitting is given, one service at a time."""

    def test_the_list_is_complete(self):
        self.assertEqual({(s, k) for s, k, ev, _, _ in self.seen if "latestDeployment" in str(ev)} - {("baseline", "baseline")} - {(s, "close_export") for s in rs.TWO_FILES}, EXPORTS)  # those: round30_one_rule

    def test_none_is_later_than_the_export_and_none_older_than_one_seen(self):
        n, day = 0, dt.timedelta(days=1)
        for step, kind in sorted(EXPORTS):
            for name in LAST:
                ev, run, now = self.at(step, kind)
                shown, newest = svc(export_of(ev), name)["latestDeployment"], self.newest(run, name)
                captured = when(export_of(ev)["captured_at"])
                if shown is None:
                    continue
                word = "CRASHED" if name == "compliance" and step != "capacity" else "SUCCESS"  # round 21, round 25: it may not run before its owner activation
                cases = [(self.new(captured + US, word), "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:" + name),
                         (self.new(captured + day / 2, word), "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:" + name), (self.new(captured, word), None)]
                if newest:
                    cases += [(None, "DEPLOYMENT_GONE:" + name), (self.new(newest[2], word), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:" + name),
                              (self.new(when(newest[2]) - day, word), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:" + name)]
                    cases += [({"id": i, "at": at, "status": word}, "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:" + name)
                              for _, i, at in self.last(run, name) if i != newest[1]]
                for what, want in cases:
                    with self.subTest(step=step, kind=kind, name=name, want=want):
                        got = self.verify(step, kind, self.deploy(ev, name, what), run, now)
                        if (step, kind) in PROVES and want and want.startswith("DEPLOYMENT_") and got != want:
                            own = LAST[name] if kind == "capacity" else step  # the step's own rule comes first there: it names the service too
                            self.assertIn(got, ("NOT_DEPLOYED:%s:%s" % (name, own), "NOT_DEPLOYED_SINCE:%s:%s" % (own, name)))
                        else:
                            self.assertEqual(got, want)
                        n += 1
        self.assertGreater(n, 300)

    def test_at_the_freeze_and_the_baseline_too(self):
        for kind in ("sitting", "admission"):
            b, _ = rs.live_shape_export(kind, captured="2026-12-22T18:00:00.5Z")
            fp.check_baseline(copy.deepcopy(b), kind)
            svc(b, "legal")["latestDeployment"]["at"] = "2026-12-22T18:00:00.500001Z"
            self.assertEqual(refused(fp.check_baseline, b, kind), "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:legal")
        ev, run, now = self.at("baseline", "baseline")
        svc(ev, "legal")["latestDeployment"]["at"] = stamp(when(ev["captured_at"]) + US)
        self.assertEqual(self.verify("baseline", "baseline", ev, run, now), "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:legal")


class ImagesBefore(Base):
    """rt-labyrinth repoint_image.py: another service's digest, copied into both columns of the close, passed unseen and blocked merge."""

    def test_what_begin_refuses(self):
        good, run, now = self.at("production-branch-repoint", "images_before")
        self.assertIsNone(self.verify("production-branch-repoint", "images_before", good, run, now))
        theirs = good["services"]["detection"]

        def row(**k):
            return lambda ev: ev["services"]["ledger"].update(k)
        for change, want in (
                (row(image_sha256=theirs["image_sha256"]), "IMAGE_DIGEST_OF_TWO_SERVICES:detection:ledger"),
                (row(**theirs), "IMAGE_DIGEST_OF_TWO_SERVICES:detection:ledger"),
                (row(image_sha256="A" * 64), "IMAGE_DIGEST:ledger"), (row(image_sha256=None), "IMAGES_BEFORE_SCHEMA"),
                (row(deployment_commit="569b029"), "IMAGES_BEFORE_COMMIT:ledger"), (row(deployment_commit="0" * 40), "IMAGES_BEFORE_COMMIT:ledger"),
                (row(deployment_id=self.frozen["target"]["services"]["ledger"]), "ID_IS_A_SERVICE_ID:deployment:ledger"),
                (row(deployment_id=theirs["deployment_id"], deployment_created_at=theirs["deployment_created_at"]), "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT"),
                (row(deployment_id=str(uuid.uuid4())), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:ledger"),
                (row(x=1), "IMAGES_BEFORE_SCHEMA"), (lambda e: e["services"].pop("ledger"), "IMAGES_BEFORE_SERVICE_SET"),
                (lambda e: e.update(x=1), "IMAGES_BEFORE_SCHEMA"), (lambda e: e.pop("captured_at"), "IMAGES_BEFORE_SCHEMA")):
            ev = copy.deepcopy(good)
            change(ev)
            with self.subTest(want):
                self.assertEqual(self.verify("production-branch-repoint", "images_before", ev, run, now), want)

    def test_each_digest_is_shown_with_its_service_at_both_ends(self):
        for kind, fact, key in (("images_before", "images_claimed", "image_sha256"), ("repoint", "images", "image_sha256")):
            note, facts, ev = self.note("production-branch-repoint", kind)
            shown = {n: r[key] for n, r in ev["services"].items()}
            self.assertIn(", ".join(n + " " + shown[n] for n in FOUR), note)
            self.assertEqual({n: x if kind == "repoint" else x["image_sha256"] for n, x in facts[fact].items()}, shown)

    def test_the_close_is_compared_with_the_file_of_the_begin(self):
        """One slip, in one file, is asked about at the terminal: a digest that is not the one of the begin, also when the two rows agree."""
        for name in FOUR:
            for how in ("wrong", "another service's"):
                ev, run, now = self.at("production-branch-repoint", "repoint")
                other = "ledger" if name != "ledger" else "detection"
                for row in (ev["services"][name], ev["services"][name]["before"]):
                    row["image_sha256"] = ev["services"][other]["image_sha256"] if how == "another service's" else "9" * 64
                if how != "wrong":
                    self.assertEqual(self.verify("production-branch-repoint", "repoint", ev, run, now), "IMAGE_DIGEST_OF_TWO_SERVICES:%s:%s" % tuple(sorted((name, other))))
                    continue
                with rs.before_the_merge():
                    facts = sr.verify_facts("repoint", ev, run.d, self.frozen, step="production-branch-repoint", ctx=run, now=now)[1]
                self.assertEqual({n: [d["field"] for d in x["differs"]] for n, x in facts["images_replaced"].items()}, {name: ["image_sha256"]})

    def test_the_four_are_built_from_four_files(self):
        """Why four different digests is no dead end: docs/deploy/railway.md gives each of the four its own Dockerfile."""
        text = (TESTS.parents[1] / "docs/deploy/railway.md").read_text()
        for f in ("detection-py/Dockerfile", "ledger-rust/Dockerfile", "orchestrator-go/Dockerfile.orchestrator", "orchestrator-go/Dockerfile.stripe-gateway"):
            self.assertIn(f, text)


class BeginNeedsTheFile(r13.LiveBase):
    def test_begin_does_not_go_on_without_it(self):
        self.history("baseline", "decisions")
        with patch.object(sr, "open_blockers", lambda n: []), rs.before_the_merge():
            self.assertEqual(refused(sr.main, ["begin", "production-branch-repoint", "--run", str(self.run), "--plan", str(self.plan)]), "PRE_EVIDENCE_REQUIRED")
            self.assertIsNone(self.status_of("production-branch-repoint"))
            self.assertIsNone(refused(self.call, "begin", "production-branch-repoint"))


# Every key of every evidence object given AFTER the repoint, and where its form was demanded before it.
#   export: every export is read by the one check of the freeze and the baseline. images: the file of the repoint's begin.
#   screen: a word, number, yes/no or a list of names read there and then. output: printed by a program of this repository.
#   time: an instant, as in every readback. git: the local repository.
SCREEN, TIME = "screen", "time"
STAGED = {"staged_services": SCREEN, "unrelated_staged_changes": SCREEN, "readback_matches_frozen_plan": SCREEN, "captured_at": TIME, "committed_at": TIME}
GUARD = {"compliance_deployments": SCREEN, "compliance_variable_names": SCREEN, "railway_config_apply_used": SCREEN, "captured_at": TIME}
FORM = {
    "close_export": "export",  # round 30
    "production_readback": {"services": "images", "result": SCREEN, "checked": SCREEN, "main_merge_commit": "git", "reviewed_head_commit": "git"},
    "adopt": "export", "converge": "export", "inventory": "export", "writer_export": "export", "commission_export": "export", "attest": {"result": SCREEN, "checked": SCREEN, "committed_at": TIME},
    "staged": {**STAGED, "converged_export": "export", "converged_values": "output", "backup_first_due_utc_seconds": SCREEN, "supervisor_logs": SCREEN,
               "through_the_coordinator": SCREEN, "seo_capabilities_by_env": SCREEN, "alert_delivery_receipt_id": SCREEN, "own_start_commands": SCREEN},
    "secret_commit": {**STAGED, "services": "images", "staged_names": SCREEN, "live_variable_names": "export", "live_names_captured_at": TIME},
    "ledger_switch": {**STAGED, "compliance_variable_names": "export", "compliance_names_captured_at": TIME},
    "routing": {**STAGED, "services": "images"},
    "seo_activation": {**STAGED, "supervisor_logs": SCREEN},
    "compliance_guard": GUARD, "commission_guard": {**GUARD, "unrelated_staged_changes": SCREEN, "staged_on_compliance": SCREEN},
    "crash": {"service": SCREEN, "deployment_id": "images", "deployment_created_at": "images", "deployment_status": "export", "crashed_at": TIME,
              "matching_email_received": SCREEN, "captured_at": TIME},
    "schedule": {"cron": "export", "trigger_launch_enabled": SCREEN, "first_due_utc_seconds": SCREEN, "captured_at": TIME, "trigger_runs": SCREEN, "supervisor_logs": SCREEN},
    "capacity": {"measured_at": TIME, "stores": SCREEN, "end_state_export": "export", "portal_health_read_from": SCREEN},
    "commission": "output"}


class FormsBeforeTheRepoint(Base):
    """Coordinator, 2026-12-23: a field a later step needs is demanded in the same form before the step that cannot be undone."""

    def test_every_key_has_its_place(self):
        kinds, repoint = set(), [s["name"] for s in K.sitting_runner.STEPS].index("production-branch-repoint")
        order = [s["name"] for s in K.sitting_runner.STEPS]
        for step, kind, ev, _, _ in self.seen:
            if order.index(step) <= repoint or kind in ("writer_state",):
                continue
            kinds.add(kind)
            if type(FORM[kind]) is dict:
                self.assertLessEqual(set(ev), set(FORM[kind]), (step, kind, "a new key: say where its form is demanded before the repoint"))
        self.assertEqual(kinds, set(FORM))

    def test_every_export_goes_through_the_check_of_the_baseline(self):
        tree = ast.parse((GATE5 / "sitting_runner.py").read_text())
        callers = {f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) for n in ast.walk(f)
                   if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "check_baseline"}
        self.assertEqual(callers, {"_baseline_check", "export_for", "binding_check", "since_sitting1"})  # the last: the freeze of an admission plan

    def shapes(self, o, path=()):
        """One path per shape of place in an export (the first of like-shaped rows)."""
        if type(o) is dict:
            for k, v in o.items():
                yield (*path, k)
                yield from self.shapes(v, (*path, k))
        elif type(o) is list and o:
            yield from self.shapes(o[0], (*path, 0))

    def test_what_the_last_export_cannot_do_without_the_first_could_not_either(self):
        """Each key of a full export taken away: if the end state refuses its FORM, the freeze refuses it too, by the same name."""
        good, run, now = self.at("capacity", "capacity")
        start, n = self.at("baseline", "baseline")[0], 0
        for path in self.shapes(good["end_state_export"]):
            late, early = copy.deepcopy(good), copy.deepcopy(start)
            name = good["end_state_export"]["services"][0]["service"]["name"]
            a, b = late["end_state_export"], early
            for i, k in enumerate(path[:-1]):
                a = a[k]
                b = svc(early, name) if path[0] == "services" and i == 1 else b[k]
            a.pop(path[-1])
            got = self.verify("capacity", "capacity", late, run, now) or ""
            if got.startswith("BASELINE_") and path[-1] in b:  # else: accepted, or a difference with the plan (a value, not a form)
                b.pop(path[-1])
                n += 1
                with self.subTest(path):
                    self.assertEqual(refused(fp.check_baseline, early, "sitting"), got)
        self.assertGreater(n, 30)

    def test_each_key_of_a_deployment(self):
        for kind in ("sitting", "admission"):
            for gone, want in (("id", "BASELINE_VALUE:latestDeployment"), ("at", "BASELINE_VALUE:latestDeployment"),
                               ("status", "BASELINE_FIELD_MISSING:service.latestDeployment.status")):
                b, _ = rs.live_shape_export(kind, captured="2026-12-22T18:00:00Z")
                svc(b, "legal")["latestDeployment"].pop(gone)
                self.assertEqual(refused(fp.check_baseline, b, kind), want)

    def test_the_keys_of_a_row_read_back_later(self):
        """The rows of merge, secret-commit and routing hold nothing the export or the file of the begin did not already show."""
        first = set(self.at("production-branch-repoint", "images_before")[0]["services"]["ledger"])
        for step, kind in (("merge", "production_readback"), ("secret-commit", "secret_commit"), ("routing", "routing")):
            for name, row in self.at(step, kind)[0]["services"].items():
                self.assertEqual(set(row) - first - {"captured_at"}, {"source"} if row.get("source") else {"source_repo", "source_branch"}, (step, name))


class NeverPasses(r19e.Admission):
    """rt-gremlin approved_refused.py: a decision that can never have an effect is refused where it is written, with the way out."""
    MORE = {  # (service, field, a value, how production differs)
        "mounts": ("legal", "mounts", {"x": "/data"}, lambda b: next(iter(svc(b, "legal")["config"]["volumeMounts"].values())).update(mountPath="/other")),
        "admin command": ("observer", "deploy:startCommand", "python x.py", lambda b: svc(b, "observer")["config"]["deploy"].update(startCommand="python x.py")),
        "volume id": ("volume:legal", "id", "0" * 8, lambda b: r19e.vol(b, "legal").update(id=str(uuid.uuid4()))),
        "volume service": ("volume:legal", "serviceId", "0" * 8, lambda b: r19e.vol(b, "legal")["mountedOn"].update(serviceId=str(uuid.uuid4()))),
        "volume path": ("volume:legal", "mountPath", "/other", lambda b: r19e.vol(b, "legal")["mountedOn"].update(mountPath="/other")),
        "volume size": ("volume:legal", "sizeMB", 10000, lambda b: r19e.vol(b, "legal").update(sizeMB=10000)),
        "volume region": ("volume:legal", "region", "us-east4", lambda b: r19e.vol(b, "legal").update(region="us-east4")),
        "ephemeral": ("environment", "isEphemeral", True, lambda b: b["environment"]["environment"].update(isEphemeral=True))}

    def test_exactly_the_entries_that_can_never_have_an_effect_are_refused(self):
        for name, (change, _, entry) in r19e.CHANGES.items():
            if entry:
                with self.subTest(name):
                    self.decide(entry)  # accepted by the parser, and it has its effect
                    self.assertIsNone(self.freeze(self.production(change))[0])
        for name, (service, field, value, change) in self.MORE.items():
            with self.subTest(name):
                self.assertEqual(refused(self.decide, (service, field, value)), "DECISIONS_ADMISSION_CHANGES:\"D16-seo\":NOT_OUR_WORDS:"
                                 "NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK:%s:\"%s\":NOT_OUR_WORDS" % (service, field))
                with patch.object(fp, "never_passes", lambda s, f: False):  # were the entry allowed: production like that is refused all the same
                    self.decide((service, field, value))
                    got = self.freeze(self.production(change))[0]
                self.assertIsNotNone(got)
                self.assertNotIn("ADMISSION_UNNAMED_CHANGE", got)

    def test_every_field_is_in_one_of_the_lists(self):
        scope = lambda s: "volume" if s.startswith("volume:") else "environment" if s == "environment" else "service"  # noqa: E731
        tried = {(scope(e[0]), e[1].split(":")[0].split("-")[0]) for _, _, e in r19e.CHANGES.values() if e} | {
            (scope(s), f.split(":")[0]) for s, f, _, _ in self.MORE.values()}
        # not tried one by one: a state or a list that behaves as the ones tried do; the deployment has its own rule
        self.assertEqual({(sc, label) for sc, _, label, _ in K.sitting_runner.FIELD_SPECS} - tried, {
            ("service", "domains"), ("service", "state"), ("service", "latestDeployment"), ("volume", "state"),
            ("environment", "buckets"), ("environment", "sharedVariableNames"), ("environment", "workspaceName")})


for _name in [n for n in dir(r19e.Admission) if n.startswith("test_")]:  # the inherited tests ran in round 19's module
    setattr(NeverPasses, _name, None)


if __name__ == "__main__":
    unittest.main()
