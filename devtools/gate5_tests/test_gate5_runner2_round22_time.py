"""Round 22, item A (K1-K4, K7, K13, K14, K31, K32, K34, K36, K37): one table for every instant. Each instant of each evidence file, of the plan and of
the freeze has a row here that says what it has to be later or earlier than, and each row is shown at its limit and one microsecond past it.
Synthetic data only."""
import ast
import contextlib
import copy
import datetime as dt
import itertools
import json
import re
import sys
import tempfile
import types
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
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round21_admission as admission  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402
import test_gate5_runner2_round21_pairs as pairs  # noqa: E402
from table_pins import K  # noqa: E402

refused, stamp, svc, when = run20.refused, run20.stamp, run20.svc, run20.when
US = dt.timedelta(microseconds=1)
A_MINUTE, HALF_AN_HOUR = dt.timedelta(seconds=60), dt.timedelta(minutes=30)
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")

# (kind, path of the instant): its limits. A limit: (relation, to what, the refusal one microsecond past it, or a text in brackets: where that is shown).
# begin / last: the step's begin, the run's last record. commit: the last commit the same file gives. "a new id": the row shows another deployment.
FRESH = lambda code: ((">=", "30 minutes ago", code), ("<=", "in 60 seconds", code))  # noqa: E731
EXPORTED = (("<=", "its captured_at", "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:%s"), (">", "the one seen last, a new id", "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:%s"))
CHANGED = (EXPORTED[0], (">", "the last commit that changed it, a new id", "NOT_DEPLOYED_SINCE:%s:%s"))  # a service the step did not change: as EXPORTED
READ_BACK = ("<=", "its captured_at", "DEPLOYMENT_CREATED_AFTER_READBACK:%s")
EARLY = "COMMITTED_AT_AFTER_THE_READBACK"
INSTANTS = {
    ("close_export", "captured_at"): ((">", "begin", "(its own new deployments are later than the begin: BASELINE_DEPLOYMENT_AFTER_THE_EXPORT comes first; an old export: round30_one_rule.TheSecondFile)"), *FRESH("CLOSE_EXPORT_NOT_FRESH")),
    ("close_export", "services.*.latestDeployment.at"): (EXPORTED[0], (">", "the last commit that changed it, a new id", "(test_gate5_runner2_round30_one_rule: every step, every service)")),
    ("baseline", "captured_at"): ((">", "begin", "BASELINE_NOT_FRESH"), *FRESH("BASELINE_NOT_FRESH")),
    ("baseline", "services.*.latestDeployment.at"): EXPORTED,
    ("images_before", "captured_at"): ((">", "last", "IMAGES_BEFORE_NOT_FRESH"), *FRESH("IMAGES_BEFORE_NOT_FRESH")),
    ("images_before", "services.*.deployment_created_at"): (READ_BACK, (">", "the one seen last, a new id", "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:%s")),
    ("repoint", "captured_at"): ((">", "begin", "REPOINT_NOT_FRESH"), *FRESH("REPOINT_NOT_FRESH")),
    ("repoint", "services.*.deployment_created_at"): (READ_BACK, (">", "the one seen last, a new id", "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:%s")),
    ("repoint", "services.*.before.deployment_created_at"): (("<=", "the reading of the begin file", "BEFORE_WAS_MADE_AFTER_THE_BEGIN:%s"),),
    ("production_readback", "services.*.captured_at"): ((">", "begin", "READBACK_NOT_FRESH"), *FRESH("READBACK_NOT_FRESH")),
    ("production_readback", "services.*.deployment_created_at"): (READ_BACK, (">", "the one seen last, a new id", "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:%s")),
    ("adopt", "captured_at"): ((">", "begin", "ADOPT_NOT_FRESH"), *FRESH("ADOPT_NOT_FRESH")),
    ("adopt", "services.*.latestDeployment.at"): EXPORTED,
    ("converge", "captured_at"): ((">", "last", "CONVERGE_NOT_FRESH"), *FRESH("CONVERGE_NOT_FRESH")),
    ("converge", "services.*.latestDeployment.at"): EXPORTED,
    ("staged", "captured_at"): ((">=", "commit", EARLY), *FRESH("%s_NOT_FRESH")),
    ("staged", "converged_export.captured_at"): ((">=", "commit", EARLY), *FRESH("CONVERGED_NOT_FRESH")),
    ("staged", "own_start_commands.captured_at"): ((">=", "commit", EARLY), *FRESH("STAGED_NOT_FRESH")),
    ("staged", "converged_values.captured_at"): ((">=", "commit", EARLY), *FRESH("CONVERGED_VALUES_NOT_FRESH")),
    ("staged", "converged_export.services.*.latestDeployment.at"): CHANGED,
    ("staged", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "every readback", EARLY)),
    ("staged", "supervisor_logs.*.deployment_created_at"): (READ_BACK, (">", "commit", "(the export of the same close: test_gate5_runner2_round30_one_rule)")),
    ("seo_activation", "supervisor_logs.*.deployment_created_at"): (READ_BACK, (">", "commit", "(the export of the same close: test_gate5_runner2_round30_one_rule)")),
    ("staged", "supervisor_logs.*.captured_at"): ((">=", "commit", EARLY), *FRESH("%s_NOT_FRESH")),  # and the coordinator's is the latest: round31_words.TheOrder
    ("seo_activation", "supervisor_logs.*.captured_at"): ((">=", "commit", EARLY), *FRESH("HEALTH_NOT_FRESH")),
    ("schedule", "supervisor_logs.*.captured_at"): ((">=", "13 minutes after the trigger's deployment", "THE_TRIGGER_MAY_STILL_ASK"), FRESH("SCHEDULE_NOT_FRESH")[1]),
    ("schedule", "supervisor_logs.*.deployment_created_at"): (READ_BACK,),
    ("inventory", "captured_at"): ((">", "last", "INVENTORY_NOT_FRESH"), *FRESH("INVENTORY_NOT_FRESH")),
    ("inventory", "services.*.latestDeployment.at"): EXPORTED,
    ("compliance_guard", "captured_at"): ((">", "last", "GUARD_NOT_FRESH"), *FRESH("GUARD_NOT_FRESH"), (">", "Compliance's deployment in the export beside it", "(SameInstant)"),
                                          (">=", "every guard file this run doubted or could not judge", "(test_gate5_runner2_round26_guard)")),
    ("writer_export", "captured_at"): ((">", "last, and 60 seconds", "SECRET_COMMIT_EXPORT_NOT_AFTER_LAST_RECORD"), *FRESH("SECRET_COMMIT_EXPORT_NOT_FRESH")),
    ("writer_export", "services.*.latestDeployment.at"): EXPORTED,
    ("secret_commit", "captured_at"): ((">=", "commit", EARLY), *FRESH("READBACK_NOT_FRESH")),
    ("secret_commit", "live_names_captured_at"): ((">=", "commit", EARLY), *FRESH("READBACK_NOT_FRESH")),
    ("secret_commit", "services.*.captured_at"): ((">=", "commit", EARLY), *FRESH("READBACK_NOT_FRESH")),
    ("secret_commit", "services.*.deployment_created_at"): (READ_BACK, (">", "commit, or the one seen last", "DEPLOYMENT_NOT_AFTER_THE_COMMIT:%s")),
    ("secret_commit", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "every readback", EARLY)),
    ("commission_guard", "captured_at"): ((">", "last", "GUARD_NOT_FRESH"), *FRESH("GUARD_NOT_FRESH"),
                                          (">", "Compliance's deployment in the export beside it", "(SameInstant)"),
                                          (">=", "every guard file this run doubted or could not judge", "(test_gate5_runner2_round26_guard)")),
    ("commission_export", "captured_at"): ((">", "last", "COMMISSION_EXPORT_NOT_FRESH"), *FRESH("COMMISSION_EXPORT_NOT_FRESH")),
    ("commission_export", "services.*.latestDeployment.at"): EXPORTED,
    ("commission", "start_command_captured_at"): ((">=", "commit", EARLY), *FRESH("COMMISSION_NOT_FRESH")),
    ("commission", "after_the_one_shot.captured_at"): ((">=", "commit", EARLY), *FRESH("COMMISSION_NOT_FRESH")),
    ("commission", "after_the_one_shot.deployment_created_at"): ((READ_BACK[0], READ_BACK[1], "DEPLOYMENT_CREATED_AFTER_READBACK:compliance"), (">", "commit", "COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT")),
    ("commission", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "every readback", EARLY)),
    ("ledger_switch", "captured_at"): ((">", "begin", "LEDGER_SWITCH_NOT_FRESH"), *FRESH("LEDGER_SWITCH_NOT_FRESH")),
    ("ledger_switch", "compliance_names_captured_at"): ((">", "begin", "LEDGER_SWITCH_NOT_FRESH"), *FRESH("LEDGER_SWITCH_NOT_FRESH")),
    ("routing", "captured_at"): ((">=", "commit", EARLY), *FRESH("READBACK_NOT_FRESH")),
    ("routing", "services.*.captured_at"): ((">=", "commit", EARLY), *FRESH("READBACK_NOT_FRESH")),
    ("routing", "services.*.deployment_created_at"): (READ_BACK, (">", "commit; the Ledger: begin", "DEPLOYMENT_NOT_AFTER_THE_COMMIT:%s")),
    ("routing", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "every readback", EARLY)),
    ("seo_activation", "captured_at"): ((">=", "commit", EARLY), *FRESH("HEALTH_NOT_FRESH")),
    ("seo_activation", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "every readback", EARLY)),
    ("crash", "deployment_created_at"): ((">", "begin", "DEPLOYMENT_NOT_AFTER_BEGIN:backup-trigger"), ("<=", "crashed_at", "DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger")),
    ("crash", "crashed_at"): ((">=", "deployment_created_at", "DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger"),
                              ("<=", "its captured_at", "CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN")),
    ("crash", "captured_at"): ((">=", "crashed_at", "CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN"), *FRESH("CRASH_NOT_FRESH")),
    # readback < deployment <= its reading: so the older end is the readback's, the younger end the reading's
    ("schedule", "captured_at"): ((">", "begin", "SCHEDULE_NOT_FRESH"), FRESH("SCHEDULE_NOT_FRESH")[0]),
    ("schedule", "trigger_runs.captured_at"): ((">=", "the trigger's deployment", "DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger"), FRESH("SCHEDULE_NOT_FRESH")[1]),
    ("schedule", "trigger_runs.deployment_created_at"): ((READ_BACK[0], READ_BACK[1], "DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger"), (">", "the readback of cron and launch", "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK")),
    ("attest", "committed_at"): ((">", "begin", "COMMITTED_AT_NOT_AFTER_THE_BEGIN"), ("<=", "in 60 seconds", EARLY)),
    ("capacity", "measured_at"): ((">", "begin", "CAPACITY_NOT_FRESH"), (">=", "30 minutes ago", "CAPACITY_NOT_FRESH"), ("<=", "in 60 seconds", "CAPACITY_FRESH_MEASUREMENT_REQUIRED")),
    ("capacity", "end_state_export.captured_at"): ((">", "begin", "END_STATE_NOT_FRESH"), *FRESH("END_STATE_NOT_FRESH")),
    ("capacity", "end_state_export.services.*.latestDeployment.at"): CHANGED,
}
# The plan and its freeze: where each is compared.
PLAN = {"baseline_captured_at": "(admission: after sitting 1's end: AfterSitting1)", "seen_at_freeze.*.*": "(no deployment older than it later: SeenAtTheFreeze)"}
PLAN_OF_AN_ADMISSION = {**PLAN, "sitting1.ended_at": "(AfterSitting1)", "sitting1.end_state.deployments.*.at": "(an older one refuses: round21_admission)",
                        "sitting1.ids.*.*.deployment.*.*": "(the ids: SeenAtTheFreeze)"}
INSTANT = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d")


def instants(o, path=()):
    if type(o) is str and INSTANT.match(o):
        yield path
    elif type(o) in (dict, list, tuple):
        for k, v in o.items() if type(o) is dict else enumerate(o):
            yield from instants(v, (*path, k))


def get(ev, path):
    for k in path:
        ev = ev[k]
    return ev


class Table(run20.Base):
    def named(self, path):
        """A path as the table writes it: the place of a row, or the name of a service, is *."""
        return ".".join("*" if type(k) is int or k in self.frozen["target"]["services"] or k == "compliance" else k for k in path)

    def service(self, ev, path):
        if path[0] == "after_the_one_shot":
            return "compliance"
        if path[0] == "trigger_runs":
            return "backup-trigger"
        row = next((get(ev, path[:i + 1]) for i, k in enumerate(path) if type(k) is int), None)
        return row["service"]["name"] if row else next((k for k in path if k in self.frozen["target"]["services"]), ev.get("service"))

    def test_every_instant_has_a_row_and_every_row_an_instant(self):
        got = {(kind, self.named(p)) for _, kind, ev, _, _ in self.seen if kind != "decisions" for p in instants(ev)}
        self.assertEqual(got, set(INSTANTS))
        self.assertEqual({self.named(p) for p in instants(self.frozen)}, set(PLAN))

    def limit(self, to, ev, path, run, now, step):
        name = self.service(ev, path)
        if to in ("begin", "commit; the Ledger: begin") and (to == "begin" or name == "ledger"):
            return self.begun(run, step)
        if to == "the reading of the begin file":
            return when(sr.chain_record(run.chain, step, "UNKNOWN")["facts"]["images_captured_at"])  # (another image than that file says: a minute earlier, round23b_before)
        if to == "last, and 60 seconds":
            return dt.datetime.fromisoformat(run.chain[-1]["at"]) + A_MINUTE
        if to == "last":
            return dt.datetime.fromisoformat(run.chain[-1]["at"])
        if to.startswith("the one seen last") or to == "commit, or the one seen last" and name != "ledger":
            seen = [x[2] for x in self.last(run, name)] + [x[1] for n, x in self.frozen["seen_at_freeze"].items() if n == name]
            return max(map(when, seen), default=None)
        if to.startswith("commit"):
            return when(ev["committed_at"])
        if to == "every readback":
            return min(when(get(ev, p)) for p in instants(ev) if p[-1].endswith("captured_at"))
        if to == "the readback of cron and launch":
            return when(ev["captured_at"])
        if to == "13 minutes after the trigger's deployment":
            return when(ev["trigger_runs"]["deployment_created_at"]) + dt.timedelta(minutes=13)
        if to == "the trigger's deployment":
            return when(ev["trigger_runs"]["deployment_created_at"])
        if to == "its captured_at":
            own = next(p for p in (path[:i] for i in range(len(path) - 1, -1, -1)) if "captured_at" in get(ev, p))
            return when(get(ev, own)["captured_at"])
        if to.startswith("the last commit that"):
            return now  # see the caller
        return {"30 minutes ago": now - HALF_AN_HOUR, "in 60 seconds": now + A_MINUTE, "crashed_at": ev.get("crashed_at") and when(ev["crashed_at"]),
                "deployment_created_at": ev.get("deployment_created_at") and when(ev["deployment_created_at"])}[to]

    def test_each_row_at_its_limit_and_past_it(self):
        self.enterContext(patch.object(sr, "TRIGGER_HAS_ENDED", rs.TRIGGER_HAS_ENDED))
        n, wrong, never_seen, seen_only = 0, [], set(), set()
        for step, kind, honest, run, now in self.seen:
            for path in instants(honest) if kind != "decisions" else ():
                for relation, to, code in INSTANTS[kind, self.named(path)]:
                    if code.startswith("("):
                        continue
                    if to == "commit" and "committed_at" not in honest:  # owner-limits: it only stages
                        self.assertEqual((step, kind), ("owner-limits", "staged"))
                        relation, to, code = ">", "begin", "STAGED_NOT_FRESH"
                    name = self.service(honest, path)
                    limit = self.limit(to, honest, path, run, now, step)
                    if to.startswith("the last commit that"):
                        changed = "closed-configuration" if kind == "staged" else run20.LAST[name]
                        if kind == "staged" and name not in run20.SEVEN:
                            seen_only.add(name)
                            limit, code = self.limit("the one seen last", honest, path, run, now, step), EXPORTED[1][2]
                        else:
                            limit, code = when(honest["committed_at"] if kind == "staged" else sr.chain_facts(run.chain, changed)["committed_at"]), "NOT_DEPLOYED_SINCE:%s:%s" % (changed, name)
                    if limit is None:
                        never_seen.add(name)
                        continue
                    code = code if "%s" not in code else code % (("HEALTH" if "activation" in step else "STAGED") if code == "%s_NOT_FRESH" else name)
                    if (kind, name) in (("routing", "ledger"), ("secret_commit", "detection"), ("secret_commit", "orchestrator"), ("secret_commit", "stripe-gateway")) and code.startswith("DEPLOYMENT_NOT_AFTER"):
                        code = ("DEPLOYMENT_NOT_AFTER_BEGIN:" if name == "ledger" else "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:") + name
                    if relation == ">" and "committed_at" in honest and limit == when(honest["committed_at"]) and path[-1] in ("at", "deployment_created_at"):
                        code = "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:" + name  # round 25: the very instant was copied from the list of deployments
                    ok, past = {">": (limit + US, limit if not (to.startswith("the last commit that") and kind == "capacity") else limit - US), ">=": (limit, limit - US), "<=": (limit, limit + US)}[relation]
                    got = []
                    for at in (ok, past):
                        ev, later = copy.deepcopy(honest), now
                        row = get(ev, path[:-1])
                        if to == "30 minutes ago":  # the same file, given later; its other readbacks a second younger
                            read = [p for p in instants(ev) if p[-1].endswith("captured_at") or p[-1] == "measured_at"]
                            at, later = max(when(get(ev, p)) for p in read), max(when(get(ev, p)) for p in read) + HALF_AN_HOUR + (limit - at)
                            for p in read:
                                get(ev, p[:-1])[p[-1]] = stamp(at + dt.timedelta(seconds=1))
                        elif (kind, to) == ("repoint", "begin") and path == ("captured_at",):  # no service was deployed in the step
                            for r in ev["services"].values():
                                r.update({k: r["before"][k] for k in ("deployment_id", "deployment_created_at")})
                        row[path[-1]] = stamp(at)
                        if path[-1] in ("at", "deployment_created_at") and "before" not in path:
                            row["deployment_id" if "deployment_id" in row else "id"] = str(uuid.uuid4())
                        if path[0] == "supervisor_logs" and path[-1] == "deployment_created_at":  # another deployment has a log of its own (round 31)
                            row["lines"] = [re.sub('"boot": "[0-9a-f]+"', '"boot": "' + "f" * 32 + '"', x) for x in row["lines"]] if name != "coordinator" else [row["lines"][-1].replace("OPENED", "FOUND_OPEN")]
                        if kind == "schedule" and path == ("captured_at",):  # the trigger is deployed after that readback, and read then
                            read = when(ev["captured_at"])
                            ev["trigger_runs"].update({k: stamp(read + i * US) for i, k in enumerate(("deployment_created_at", "captured_at"), 1)})
                        got.append((self.verify(step, kind, ev, run, later) or "").split("|")[0])
                    n += 1
                    if got[0] == code or got[1] != code:
                        wrong.append((step, kind, self.named(path), name, relation, to, code, got))
        self.assertEqual(wrong, [])
        self.assertEqual(seen_only, set(FOUR))
        self.assertEqual(never_seen, {"backup-trigger", "compliance", "coordinator", "observer"})  # not deployed at the freeze: nothing is seen before the first
        self.assertGreater(n, 250)


# What reads an instant out of a file or a record: function -> how often. A comparison elsewhere is looked at here, and gets its row above.
COMPARES = {
    "deployed_by_nobody": 2,  # when a deployment was made, against the begin and the close of every step (round 28)
    "after_the_findings": 3,  # a file of a begin and the findings `deployed by hand` (round 30)
    "export_first": 4,  # an export and the doubts this run wrote down (round 28)
    "canonical_instant": 1, "instant_or_none": 2, "typed_instant": 1, "fresh_capture": 3, "second_of": 1, "guard_faults.is_a_time": 1,  # read or spell one instant; the freshness rule
    "images_before_check": 1,  # when the file of the repoint's begin was read: recorded for its close (round 23, N27)
    "at_the_commit": 3, "shown_ids_of": 1, "same_moment": 2, "capture_gate": 1,  # every field of EVIDENCE_KINDS: the begin, the last record, the last commit
    "deployment_rule": 5, "not_older": 2, "newest_seen": 1, "made_after": 2,  # the deployments of rows and exports
    "repoint_check": 5, "replaced_rows": 2, "same_compliance": 2, "every_compliance_row": 1, "since_sitting1": 2, "health_read_before": 1,  # two files, or a file and a record
    "supervisor_lines": 2, "line_times": 1, "in_the_order_of_a_log": 2, "read_in_their_order": 4, "after_the_trigger": 1,  # whose log it is, that it was read after that deployment (option B), and the coordinator's last of all (round 31)
    "close_export_check": 5, "Rehearsal.closing": 1,  # the trigger's deployment and the export after it (round 31)
    "trigger_runs": 2,  # the deployment that took cron and launch over: after their readback
    "_verify_kind": 5,  # the crash: two pairs; schedule-activation: its readback is its commit, and is judged before the deployment that follows it
    "_baseline_check": 1, "export_for": 2, "converge_values": 2, "verify_facts": 1,  # older limits of single exports; the health instant recorded
    "clock_goes_on": 1, "six_hours_of_admission": 1, "last_full_comparison": 1, "newer_than_doubts": 2, "read_doubt": 1, "read_at": 1, "instant": 1, "_run_writer.on_ready": 2}  # records and the clock


class NoOtherComparison(unittest.TestCase):
    maxDiff = None

    def test_every_function_that_reads_an_instant(self):
        got = {}

        def walk(node, where):
            for c in ast.iter_child_nodes(node):
                if isinstance(c, ast.Call) and (getattr(c.func, "id", None) or getattr(c.func, "attr", None)) in ("canonical_instant", "instant_of", "fromisoformat", "fresh_capture"):
                    got[".".join(where)] = got.get(".".join(where), 0) + 1
                walk(c, where + (c.name,) if isinstance(c, (ast.FunctionDef, ast.ClassDef)) else where)
        walk(ast.parse((TESTS.parents[1] / "deploy/gate5/sitting_runner.py").read_text()), ())
        self.assertEqual(got, COMPARES)


class SameInstant(r18e.Base):
    """Rule 5: the guard is read after the deployment of Compliance the export beside it shows; the real begin of both guarded steps."""
    CODE = "GUARD_AND_EXPORT_DISAGREE:GUARD_OLDER_THAN_THE_DEPLOYMENT:READ_BOTH_AGAIN"

    def test_secret_commit(self):
        g, e = self.files()
        read = when(e["captured_at"]) - US
        g["captured_at"] = stamp(read)
        for at, want in ((read + US, self.CODE), (read, self.CODE), (read - US, None)):
            svc(e, "compliance")["latestDeployment"].update(id=str(uuid.uuid4()), at=stamp(at))
            self.assertEqual(self.begin(self.ev(g), self.ev(e)), want)
            self.assertEqual((self.status_of("secret-commit"), sr.status(self.run)["stopped"]), (None if want else "UNKNOWN", False))

    def test_the_commissioning(self):
        step = "compliance-commission"
        self.history(*pairs.STEPS[pairs.STEPS.index("secret-commit"):pairs.STEPS.index(step)])
        guard = {**T.commission_guard(), "compliance_variable_names": rs.guard_names(self.run, self.frozen)}
        read = when(guard["captured_at"])
        for at, want in ((read, self.CODE), (read - US, None)):
            e = rs.commission_export(self.frozen, self.run)
            e["captured_at"] = stamp(read + US)
            svc(e, "compliance")["latestDeployment"].update(id=str(uuid.uuid4()), at=stamp(at))
            with contextlib.redirect_stdout(self.out):
                got = refused(sr.main, ["begin", step, "--run", str(self.run), "--plan", str(self.plan), "--evidence", self.ev(guard), "--production-export", self.ev(e)])
            self.assertEqual(got, want)


class OneCommitPerService(run20.Base):
    """Rules 7, 13, 15 and 40: one time for all, or one for each service; deployed one after the other, each after its own commit."""
    SERVICES = ("coordinator", "observer")

    def own(self, step="control-activation", kind="staged"):
        ev, run, now = self.at(step, kind)
        first = self.begun(run, step) + US
        last = min(when(get(ev, p)) for p in instants(ev) if p[-1].endswith("captured_at"))
        return ev, run, now, {n: stamp(first + (last - first) * i / len(ev["staged_services"])) for i, n in enumerate(sorted(ev["staged_services"]), 1)}

    def test_a_time_for_each(self):
        for step, kind, rows in (("closed-configuration", "staged", run20.SEVEN), ("routing", "routing", ("detection", "orchestrator", "stripe-gateway"))):
            ev, run, now, own = self.own(step, kind)
            own = {n: stamp(when(t) + 7 * US) for n, t in own.items()}  # round 27: the time of nobody's deployment, also not of a service this step does not touch
            ev["committed_at"] = own
            for order in (sorted(own), sorted(own, reverse=True)):
                times = dict(zip(order, sorted(own.values(), key=when)))
                ev["committed_at"] = times
                for late, bad in ((US, False), (dt.timedelta(0), True), (-US, True)):
                    for n in rows:
                        at = stamp(when(times[n]) + late)
                        if kind == "staged":
                            svc(ev["converged_export"], n)["latestDeployment"].update(id=str(uuid.uuid4()), at=at)
                            if n in ev["own_start_commands"]["services"]:  # its page was read too (round 28)
                                ev["own_start_commands"]["services"][n]["deployment_id"] = svc(ev["converged_export"], n)["latestDeployment"]["id"]
                            ev["converged_export"]["captured_at"] = ev["converged_values"]["captured_at"] = ev["captured_at"]
                        else:
                            ev["services"][n].update(deployment_id=str(uuid.uuid4()), deployment_created_at=at)
                    ev["captured_at"] = stamp(now)
                    for x in (*(ev["services"].values() if kind == "routing" else ()), *([ev["converged_export"], ev["converged_values"], ev["own_start_commands"]] if kind == "staged" else ())):
                        x["captured_at"] = stamp(now)
                    with rs.before_the_merge():
                        try:
                            facts = sr.verify_facts(kind, copy.deepcopy(ev), run.d, self.frozen, step=step, ctx=run, now=now)[1]
                            self.assertFalse(bad)
                            self.assertEqual({n: when(t) for n, t in facts["committed_at_by_service"].items()}, {n: when(t) for n, t in times.items()})
                            self.assertEqual(when(facts["committed_at"]), max(map(when, times.values())))
                        except sr.Refused as e:
                            self.assertTrue(bad, (step, order, str(e)))
                            if late:
                                line = next(x for x in e.more if "deploy_once_more" in x)
                                self.assertEqual(line["deploy_once_more"], sorted(rows))  # rule 40: all of them at once
                                self.assertIn("is committed_at really the time of the commit?", line["how"])
                            else:  # round 25: the times of the deployments themselves
                                self.assertEqual(e.more[0]["is_when_railway_made_the_deployment_of"], sorted(rows))
                    # the same file with one time for all: the services deployed between the commits refuse
                    self.assertIsNotNone(self.verify(step, kind, {**ev, "committed_at": max(times.values(), key=when)}, run, now))

    def test_the_services_named_are_the_steps(self):
        ev, run, now, own = self.own()
        self.assertEqual(sorted(own), sorted(self.SERVICES))
        for given, code in (({k: v for k, v in own.items() if k != "observer"}, "COMMITTED_AT_SERVICES"), ({**own, "seo": own["observer"]}, "COMMITTED_AT_SERVICES"),
                            ({}, "COMMITTED_AT_NOT_READ"), ({**own, "observer": None}, "COMMITTED_AT_NOT_READ"), ({**own, "observer": "2026-12-24T22:05Z"}, "COMMITTED_AT_NEEDS_THE_SECONDS"),
                            ({**own, "observer": stamp(self.begun(run, "control-activation"))}, "COMMITTED_AT_NOT_AFTER_THE_BEGIN"),
                            ({**own, "observer": stamp(when(ev["captured_at"]) + US)}, "COMMITTED_AT_AFTER_THE_READBACK"), (own, None)):
            self.assertEqual(self.verify("control-activation", "staged", {**ev, "committed_at": given}, run, now), code)

    def test_the_end_state_with_a_time_for_each(self):
        """Rule 40: the coordinator deployed and looked at before the observer was committed, or the other way round: capacity passes without a redeploy."""
        for first, second in (self.SERVICES, self.SERVICES[::-1]):
            ev, run, now = self.at("capacity", "capacity")
            i = next(i for i, r in enumerate(run.chain) if (r["step"], r["status"]) == ("control-activation", "PASS"))
            chain = copy.deepcopy(run.chain[:])
            one, two = self.begun(run, "control-activation") + US, when(chain[i]["facts"]["committed_at"])
            chain[i]["facts"]["committed_at_by_service"] = {first: stamp(one), second: stamp(two)}
            for r in chain[i:]:  # round 30: the exports of the closes showed the two deployments of the walk, not those of this test
                for n in self.SERVICES:
                    ((r["facts"] or {}).get("ids") or {}).get("deployment", {}).pop(n, None)
            run = copy.copy(run)
            run.chain = sr.Chain(chain, "0" * 64, False)
            self.deploy(ev, first, self.new(one + US))
            self.deploy(ev, second, self.new(two + US))
            self.assertIsNone(self.verify("capacity", "capacity", ev, run, now))
            self.deploy(ev, first, self.new(one - US))  # at `one` itself: a copied time (round 25), and the begin of the step counts
            self.assertEqual(self.verify("capacity", "capacity", ev, run, now), "NOT_DEPLOYED_SINCE:control-activation:" + first)

    def test_the_end_state_names_every_service_at_once(self):
        ev, run, now = self.at("capacity", "capacity")
        late = ("coordinator", "observer", "portal", "seo")
        for n in ("coordinator", "observer", "seo"):
            self.deploy(ev, n, self.new(self.begun(run, run20.LAST[n])))
        with self.assertRaises(sr.Refused) as c, rs.before_the_merge():
            sr.verify_facts("capacity", ev, run.d, self.frozen, step="capacity", ctx=run, now=now)
        self.assertEqual(c.exception.more[0]["deploy_once_more"], [n for n in late if n != "portal"])

    def test_nothing_was_staged(self):
        """Rule 13: the begin export of secret-commit listed no staged name: no commit, no time; the begin counts."""
        ev, run, now = self.at("secret-commit", "secret_commit")
        i = next(i for i, r in enumerate(run.chain) if (r["step"], r["status"]) == ("secret-commit", "UNKNOWN"))
        for names, exempt in (([], True), (["ledger.X"], False)):
            chain = copy.deepcopy(run.chain[:])
            chain[i]["facts"]["staged_writer_names"] = names
            r = types.SimpleNamespace(chain=sr.Chain(chain, "0" * 64, False))
            self.assertIs(sr.nothing_to_commit(r, "secret-commit"), exempt)
            self.assertFalse(sr.nothing_to_commit(r, "routing"))
            self.assertEqual(dt.datetime.fromisoformat(sr.changed_at(r, "secret-commit")), self.begun(run, "secret-commit"))
            chain.append({**chain[i], "status": "PASS", "facts": {}})
            r.chain = sr.Chain(chain, "0" * 64, False)
            self.assertEqual(refused(sr.changed_at, r, "secret-commit"), None if exempt else "COMMITTED_AT_NOT_RECORDED:secret-commit")
        ev.pop("committed_at")
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ev.json"
        path.write_text(json.dumps(ev))
        self.assertNotIn("committed_at", sr.load_evidence_full(path, "secret-commit", False)[0])
        self.assertEqual(refused(sr.load_evidence_full, path, "secret-commit"), "COMMITTED_AT_REQUIRED")
        at = self.begun(run, "secret-commit")
        for late, want in ((US, None), (dt.timedelta(0), "DEPLOYMENT_NOT_AFTER_BEGIN:ledger")):
            ev["services"]["ledger"].update(deployment_id=str(uuid.uuid4()), deployment_created_at=stamp(at + late))
            self.assertEqual(self.verify("secret-commit", "secret_commit", ev, run, now), want)

    def test_which_steps_ask_for_it(self):
        """Rule 9: the commissioning too."""
        ev = self.at("compliance-commission", "commission")[0]
        self.assertIn("committed_at", ev)
        ev.pop("committed_at")
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ev.json"
        path.write_text(json.dumps(ev))
        self.assertEqual({s["name"] for s in K.sitting_runner.STEPS if refused(sr.load_evidence_full, path, s["name"]) == "COMMITTED_AT_REQUIRED"}, set(pairs.COMMITTED))


class HealthReadBefore(run20.Base):
    def test_the_note_names_them(self):
        """Rule 53: no close file ties a health readback to a deployment; a redeploy afterwards is named at the end."""
        text = "; deployed again after its health was read at its activation, so look at it now: "
        ev, run, now = self.at("capacity", "capacity")
        note = lambda e: sr.verify_facts("capacity", e, run.d, self.frozen, step="capacity", ctx=run, now=now)[0]  # noqa: E731
        with rs.before_the_merge():
            self.assertNotIn(text, note(ev))
            for step in K.sitting_runner.HEALTH_STEPS:
                read = when(sr.chain_facts(run.chain, step)["health_read_at"])
                for n in ("coordinator", "observer") if step == "control-activation" else (step.split(":")[1],):
                    for late, said in ((US, True), (dt.timedelta(0), False)):
                        e = copy.deepcopy(ev)
                        self.deploy(e, n, self.new(read + late))
                        self.assertEqual(text + n in note(e), said, (n, late))


class SeenAtTheFreeze(run20.Base):
    def test_no_older_one_later(self):
        """Rule 10: the export the plan is frozen from counts as seen: at the baseline, before any record of the run."""
        seen = self.frozen["seen_at_freeze"]
        ev, run, now = self.at("baseline", "baseline")
        self.assertGreater(len(seen), 5)
        names = sorted(seen)
        for n in names:
            for late, want in ((dt.timedelta(0), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:" + n), (US, None)):
                self.assertEqual(self.verify("baseline", "baseline", self.deploy(copy.deepcopy(ev), n, self.new(when(seen[n][1]) + late)), run, now), want)
        other = self.deploy(copy.deepcopy(ev), names[0], {**self.new(ev["captured_at"]), "id": seen[names[1]][0]})
        self.deploy(other, names[1], self.new(ev["captured_at"]))
        self.assertEqual(self.verify("baseline", "baseline", other, run, now), "READBACK_ID_OF_OTHER_SERVICE:%s:%s" % (names[0], names[1]))

    def test_a_plan_without_it_does_not_load(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "plan.json"
        path.write_text(json.dumps(self.frozen))
        self.assertIsNone(refused(sr.load_plan, path))
        path.write_text(json.dumps({k: v for k, v in self.frozen.items() if k != "seen_at_freeze"}))
        self.assertEqual(refused(sr.load_plan, path), "FROZEN_PLAN")


class AfterSitting1(admission.Admission):
    test_every_status_of_every_service = test_all_twelve_down = test_asleep_only_where_it_is_on = test_whose_deployment_it_is = test_gone_and_older = None
    test_the_way_out_is_a_redeploy_and_a_new_export = test_the_change_of_a_status_is_named = test_the_keys_of_the_later_steps = None
    test_the_same_production_passes = None

    def test_the_freeze_is_of_an_export_made_after_it(self):
        """Rule 11: the last record of sitting 1 decides; for the plan of an admission every instant is in the table."""
        ended = json.loads(max(self.run.glob("rec-*.json")).read_text())["at"]
        b = self.production()
        real = sr._sitting1_read
        for late, want in ((dt.timedelta(0), "BASELINE_NOT_AFTER_SITTING_1:EXPORT_AGAIN"), (US, None)):
            def ends(*a):
                got = real(*a)
                self.assertEqual(got[3], ended)
                return (*got[:3], stamp(when(b["captured_at"]) - late))  # noqa: B023
            with patch.object(sr, "_sitting1_read", ends):
                self.assertEqual(self.freeze(b)[0], want)
        self.assertIsNone(self.freeze(b)[0])
        plan = json.loads(self.adm_plan.read_text())
        self.assertEqual(plan["sitting1"]["ended_at"], ended)
        self.assertEqual(plan["seen_at_freeze"], {x["service"]["name"]: [x["latestDeployment"]["id"], x["latestDeployment"]["at"]] for x in b["services"]})
        self.assertEqual({Table.named(self, p) for p in instants(plan)}, set(PLAN_OF_AN_ADMISSION))

    def test_every_id_of_sitting_1_is_known(self):
        """Rule 55 (K37): not only the end state: a deployment, a receipt, any id any record of sitting 1 holds, given for another service."""
        chain = sr.open_run(self.run, self.plan)[0].chain
        ids = {(role, n, x[0]) for r in chain for role, rows in ((r["facts"] or {}).get("ids") or {}).items() for n, x in rows.items()}
        last = {x["latestDeployment"]["id"] for x in self.end["services"]}
        old = sorted(x for x in ids if x[2] not in last and sr.freeze_plan.UUID.fullmatch(x[2]))
        self.assertGreater(len(old), 3)
        for role, name, i in old:
            other = "seo" if name != "seo" else "legal"
            got = self.freeze(self.shows(**{other: {**self.new(), "id": i}}))[0]
            self.assertEqual(got, "READBACK_ID_OF_OTHER_SERVICE:%s:%s" % (other, name) if role == "deployment" else "ID_IS_A_%s_ID:deployment:%s" % (role.upper(), other))


class Clock(r18e.Base):
    """Rule 12 (K34): no begin and no close while the clock is behind the last record; how long to wait, or that the clock is wrong."""

    def under(self, seconds):
        last = dt.datetime.fromisoformat(sr.open_run(self.run, self.plan)[0].chain[-1]["at"])

        class Behind(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return last - dt.timedelta(seconds=seconds)
        return patch.object(sr.dt, "datetime", Behind)

    def test_begin_close_and_the_record(self):
        begin = lambda: self.begin(self.ev(self.files()[0]), self.ev(self.files()[1]))  # noqa: E731
        wait = "CLOCK_IS_BEHIND_THE_LAST_RECORD:WAIT_%d_SECONDS_AND_TRY_AGAIN"
        wrong = "CLOCK_IS_BEHIND_THE_LAST_RECORD:IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT"
        cases = ((0.000001, wait % 1), (2.5, wait % 3), (120, wait % 120), (120.1, wrong), (7200, wrong))
        for behind, code in cases:
            with self.under(behind):
                self.assertEqual(begin(), code)
        self.assertIsNone(self.status_of("secret-commit"))
        self.assertIsNone(begin())
        for behind, code in cases:
            with self.under(behind):
                self.assertEqual(refused(self.close, "secret-commit", self.close_evidence()), code)
        self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")
        n = len(list(self.run.glob("rec-*.json")))
        run = sr.open_run(self.run, self.plan)[0]
        with self.under(1):  # as the record is written: a clock set back during the typed answer
            self.assertEqual(refused(run.append, "secret-commit", "PASS"), wait % 1)
        self.assertEqual(len(list(self.run.glob("rec-*.json"))), n)
        self.assertFalse(sr.status(self.run)["stopped"])
        self.assertEqual(self.close("secret-commit", self.close_evidence()), 0)


class RepointRows(claim.Commands):
    """Rules 6, 16 and 54, by the real commands."""

    def test_a_before_made_after_the_begin(self):
        """rt-gremlin: the deployment the changed branch made, given as the one that ran at the begin: same image in both rows, nothing to compare."""
        truth = self.seen_at_baseline
        self.assertIsNone(self.begin(truth))
        new = {**truth, "ledger": claim.made("ledger", 0, "9" * 64)}
        again = {**new, "ledger": claim.made("ledger", 0, "9" * 64)}
        for before, now in ((new, new), (new, again)):
            self.assertEqual(self.finish(before, now), "BEFORE_WAS_MADE_AFTER_THE_BEGIN:ledger")
            self.assertEqual(self.asked, [])
        self.assertEqual(self.finish(truth, new), "REPOINT_IMAGE_CHANGED:ledger")
        self.assertIsNone(self.finish(truth))

    def test_the_clock_of_the_mac_is_behind(self):
        """The second arm: the begin file, accepted, named this deployment already, with a creation time after the begin record (the file allows 60 seconds)."""
        at = lambda s: stamp(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=s))  # noqa: E731
        truth = {**self.seen_at_baseline, "ledger": {**claim.made("ledger", 0), "deployment_created_at": at(20)}}
        ev = {"captured_at": at(25), "ledger_log_path": rs.LEDGER_LOG, "services": {n: {**truth[n], "deployment_status": "SUCCESS"} for n in FOUR}}
        with rs.before_the_merge():
            self.assertIsNone(refused(self.call, "begin", claim.REPOINT, "--evidence", self.ev(ev)))
        now = {"captured_at": at(30)}
        another = {**truth, "ledger": {**truth["ledger"], "deployment_id": str(uuid.uuid4())}}
        later = {**truth, "ledger": {**truth["ledger"], "deployment_created_at": at(22)}}
        for before in (another, later):  # the id AND the time as it named them
            self.assertEqual(self.finish(before, change=lambda e: e.update(now)), "BEFORE_WAS_MADE_AFTER_THE_BEGIN:ledger")
        self.assertIsNone(self.finish(truth, change=lambda e: e.update(now)))
        self.assertEqual(self.asked, [])

    def test_a_lie_at_the_begin(self):
        """The coordinator's condition: an id counts as named only from a row that passed the begin checks: not one of the future, not one made after the file."""
        future = lambda s: {**self.seen_at_baseline, "ledger": {**claim.made("ledger", 0), "deployment_created_at": stamp(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=s))}}  # noqa: E731
        for seconds in (21, 50, 3600):  # the file says it was read 20 seconds from now: 60 are allowed
            self.assertEqual(self.begin(future(seconds)), "DEPLOYMENT_CREATED_AFTER_READBACK:ledger")
            self.assertIsNone(self.status_of(claim.REPOINT))
        # the id of another service: its own row passes; at the close it is a question that names both services (rule 54)
        truth = {**self.seen_at_baseline, "ledger": claim.made("ledger", 6), "detection": claim.made("detection", 5)}
        self.assertIsNone(self.begin({**truth, "ledger": truth["detection"], "detection": truth["ledger"]}))
        now = {**truth, "ledger": claim.made("ledger", 0), "detection": claim.made("detection", 0)}
        self.assertIsNone(self.finish(truth, now))
        shown = self.out.getvalue()
        for mine, other in (("ledger", "detection"), ("detection", "ledger")):
            self.assertIn(json.dumps("the deployment of " + other), shown)
            rows = self.record()["facts"]["images_replaced"][mine]["differs"]
            self.assertIn({"field": "deployment_id", "earlier": "the deployment of " + other, "source": "the file of this begin", "now": truth[mine]["deployment_id"], "row": "before"}, rows)

    def test_an_id_the_begin_gave_to_another_service_as_the_one_of_now(self):
        """Rule 54, `after`: only that differs, and it is asked."""
        truth = {**self.seen_at_baseline, "detection": claim.made("detection", 5)}
        self.assertIsNone(self.begin(truth))
        gone = {**truth, "detection": self.seen_at_baseline["detection"]}
        now = {**gone, "detection": claim.made("detection", 0), "ledger": {**truth["ledger"], "deployment_id": truth["detection"]["deployment_id"],
                                                                         "deployment_created_at": truth["detection"]["deployment_created_at"]}}
        self.assertIsNone(self.finish(gone, now))
        self.assertIn("REPLACE ledger", self.asked)
        self.assertIn("the deployment of detection", json.dumps(self.record()["facts"]["images_replaced"]["ledger"]))

    def test_no_wrong_close_file_lets_a_changed_image_through(self):
        """Rule 16: the deployment that runs now has another image. Every row Railway shows of the four services, each given as `before` and as the one of now.
        A pair with the new image passes only when `before` is a real deployment from before the begin with that same image, and then the digest is looked up."""
        old, new = rs.IMAGES["ledger"], "9" * 64
        truth = {**self.seen_at_baseline, "ledger": claim.made("ledger", 8, old)}
        pool = {"the baseline's": self.seen_at_baseline["ledger"], "older": claim.made("ledger", 86400, old), "an old one with the new image": claim.made("ledger", 9, new),
                "ran at the begin": truth["ledger"], "another's": truth["detection"]}
        self.assertIsNone(self.begin(truth))
        pool.update({"made by the change": claim.made("ledger", 0, new), "made by a redeploy": claim.made("ledger", 0, new), "a rollback": claim.made("ledger", 0, old)})
        for r in pool.values():
            self.railway[r["deployment_id"]] = r["image_sha256"]
        passed, frozen = {}, self.frozen
        run = sr.open_run(self.run, self.plan)[0]
        for (a, before), (b, now) in itertools.product(pool.items(), repeat=2):
            ev = T.repoint(frozen)
            for n in FOUR:
                ev["services"][n].update(truth[n], before=truth[n])
            ev["services"]["ledger"].update(now, before=before)
            with rs.before_the_merge():
                try:
                    facts = sr.verify_facts("repoint", ev, run.d, frozen, step=claim.REPOINT, ctx=run)[1]
                    x = facts.get("images_replaced", {}).get("ledger")
                    passed[a, b] = x and ("look" if x["confirmed_by"] == claim.LOOK else "name")
                except sr.Refused:
                    pass
        self.assertEqual({k: v for k, v in passed.items() if pool[k[1]]["image_sha256"] == new}, NEW_IMAGE)
        self.assertEqual({k: v for k, v in passed.items() if pool[k[1]]["image_sha256"] != new}, SAME_IMAGE)
        self.assertEqual({pool[a]["image_sha256"] == pool[b]["image_sha256"] for a, b in passed}, {True})


NEW_IMAGE = {("an old one with the new image", now): "look" for now in ("an old one with the new image", "made by the change", "made by a redeploy")}
SAME_IMAGE = {  # nothing to hide: the image did not change. None: no question; name: REPLACE is typed for a row that differs from an earlier file
    ("ran at the begin", "ran at the begin"): None, ("ran at the begin", "a rollback"): None,
    ("the baseline's", "the baseline's"): "name", ("the baseline's", "ran at the begin"): "name", ("the baseline's", "a rollback"): "name",
    ("older", "the baseline's"): "name", ("older", "ran at the begin"): "name", ("older", "a rollback"): "name"}

if __name__ == "__main__":
    unittest.main()
