"""Round 22, rule 52: whole sittings by the runner's own commands, on a production that keeps its state (honest_operator.py).
1. The honest sitting: every file is what production shows; every command passes.
2. The same sitting, with the mistakes of the literal table MISTAKES made on the way, one at a time, each at the first and at the last step it fits: every one is refused for
   its own reason, records nothing and stops nothing, and the right file then passes.
3. Three seeds of real life, chosen so that every kind of event happens: no dead end.
Synthetic data only."""
import collections
import copy
import datetime as dt
import json
import sys
import unittest
import uuid
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
from table_pins import K  # noqa: E402

STEPS = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]


class Sitting(h.Operator, r13.LiveBase):
    def begin_a_sitting(self, **life):
        self.start(lambda raw: fp.freeze(raw, rs.reviewed_head()), **life)

    def item_a(self):
        """Whether the runner has item A of round 22: its plan says what was seen at the freeze (rule 10)."""
        return "seen_at_freeze" in self.frozen

    def mistyped(self, act):
        self.mistypes = True
        try:
            return act()
        finally:
            self.mistypes = False

    def without_a_key(self, act):
        self.locked = True
        try:
            return act()
        finally:
            self.locked = False


# ---- the mistakes
def put(*path_value):
    """The file with the value at that path."""
    *path, value = path_value

    def change(ev, op):
        ev = copy.deepcopy(ev)
        o = ev
        for k in path[:-1]:
            o = o[k]
        o[path[-1]] = value(o[path[-1]], op) if callable(value) else value
        return ev
    return change


def without(*path):
    def change(ev, op):
        ev = copy.deepcopy(ev)
        o = ev
        for k in path[:-1]:
            o = o[k]
        del o[path[-1]]
        return ev
    return change


def shifted(**by):
    seconds = dt.timedelta(**by).total_seconds()
    return lambda v, op: h.moved(v, seconds)


def service(ev, name):
    return next(s for s in ev["services"] if s["service"]["name"] == name)


def in_export(name, change):
    def go(ev, op):
        ev = copy.deepcopy(ev)
        change(service(ev, name))
        return ev
    return go


def neighbours(*keys):
    """The Ledger's row with these values of the row beside it."""
    return put("services", "ledger", lambda row, op: {**row, **{k: op.last["services"]["detection"][k] for k in keys}})


def swapped(ev, op):
    ev = copy.deepcopy(ev)
    row = ev["services"]["ledger"]
    for k in ("deployment_id", "deployment_created_at"):
        row[k], row["before"][k] = row["before"][k], row[k]
    return ev


def typo(v, op):
    return v[:-1] + ("0" if v[-1] != "0" else "1")


def raw(text):
    return lambda ev, op: op.ev(None, raw=text(ev) if callable(text) else text)


def keys(*wanted):
    return lambda ev: type(ev) is dict and set(wanted) <= set(ev)


def rows(*wanted):
    return lambda ev: type(ev) is dict and type(ev.get("services")) is dict and "ledger" in ev["services"] and set(wanted) <= set(ev["services"]["ledger"])


an_export = keys("environment", "services")
CAPTURED, COMMITTED = keys("captured_at"), keys("committed_at")
RUNS_NOW, THE_REPOINT = rows("deployment_status"), rows("before")
READ_BACK = lambda ev: rows("captured_at", "deployment_commit")(ev)  # noqa: E731
NO_GUARD = lambda ev: "compliance_deployments" not in ev  # noqa: E731 - a damaged guard file is not refused: it ends the run (round 14; its own tests)
OTHER_ID = "0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b"

# (what he does; "begin", "close" or "both"; which files it fits; the file he gives; the refusals, up to their first colon: all that come at all the steps it fits)
MISTAKES = (
    # the file as a whole
    ("half of the file", "both", NO_GUARD, raw(lambda ev: str(ev)[:60]), "EVIDENCE_MALFORMED"),
    ("an empty file", "both", lambda ev: True, raw(""), "EVIDENCE_MALFORMED"),
    ("another JSON", "both", lambda ev: True, lambda ev, op: {"hello": 1},
     "BASELINE_SCHEMA IMAGES_BEFORE_SCHEMA REPOINT_SCHEMA READBACK_SCHEMA COMMITTED_AT_REQUIRED THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE "
     "SECRET_COMMIT_SCHEMA STAGED_SCHEMA CRASH_SCHEMA SCHEDULE_READBACK ATTESTATION_INCOMPLETE CAPACITY_MEASURED_AT_NOT_CANONICAL"),
    ("the name of a file that is not there", "both", lambda ev: True, lambda ev, op: str(op.root / "nothing.json"), "EVIDENCE_UNREADABLE"),
    ("a directory", "both", lambda ev: True, lambda ev, op: str(op.root), "EVIDENCE_NOT_A_REGULAR_FILE"),
    ("one field more", "both", NO_GUARD, lambda ev, op: {**ev, "note": "looks good"},
     "BASELINE_UNKNOWN_KEY IMAGES_BEFORE_SCHEMA REPOINT_SCHEMA READBACK_SCHEMA STAGED_SCHEMA SECRET_COMMIT_SCHEMA COMMISSION_SCHEMA "
     "CRASH_SCHEMA SCHEDULE_READBACK ATTESTATION_INCOMPLETE CAPACITY_MEASUREMENT_SCHEMA"),
    # times
    ("read 31 minutes ago", "both", CAPTURED, put("captured_at", shifted(minutes=-31)),
     "BASELINE_NOT_FRESH IMAGES_BEFORE_NOT_FRESH DEPLOYMENT_CREATED_AFTER_READBACK BASELINE_DEPLOYMENT_AFTER_THE_EXPORT STAGED_NOT_FRESH "
     "GUARD_OLDER_THAN_A_DOUBT READBACK_NOT_FRESH LEDGER_SWITCH_NOT_FRESH HEALTH_NOT_FRESH CRASH_AFTER_THE_READBACK SCHEDULE_NOT_FRESH"),
    ("Los Angeles time written as UTC", "both", CAPTURED, put("captured_at", shifted(hours=-8)),
     "BASELINE_NOT_FRESH IMAGES_BEFORE_NOT_FRESH DEPLOYMENT_CREATED_AFTER_READBACK BASELINE_DEPLOYMENT_AFTER_THE_EXPORT STAGED_NOT_FRESH "
     "GUARD_OLDER_THAN_A_DOUBT READBACK_NOT_FRESH LEDGER_SWITCH_NOT_FRESH HEALTH_NOT_FRESH CRASH_AFTER_THE_READBACK SCHEDULE_NOT_FRESH"),
    ("a time in the future", "both", CAPTURED, put("captured_at", shifted(minutes=5)),
     "BASELINE_NOT_FRESH IMAGES_BEFORE_NOT_FRESH REPOINT_NOT_FRESH ADOPT_NOT_FRESH CONVERGE_NOT_FRESH STAGED_NOT_FRESH INVENTORY_NOT_FRESH "
     "GUARD_NOT_FRESH SECRET_COMMIT_EXPORT_NOT_FRESH READBACK_NOT_FRESH COMMISSION_EXPORT_NOT_FRESH LEDGER_SWITCH_NOT_FRESH HEALTH_NOT_FRESH "
     "CRASH_NOT_FRESH TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK"),  # the last: the file is given a quarter of an hour after its readback (round 31), so five minutes later is no future
    ("no time", "both", lambda ev: CAPTURED(ev) and NO_GUARD(ev), without("captured_at"),
     "BASELINE_FIELD_MISSING IMAGES_BEFORE_SCHEMA REPOINT_SCHEMA STAGED_SCHEMA SECRET_COMMIT_SCHEMA CRASH_SCHEMA SCHEDULE_READBACK"),
    # (not at secret-commit: this production shows the writer's names live and nothing staged there, so there is no commit to forget: K32)
    ("the commit forgotten", "close", lambda ev: COMMITTED(ev) and "staged_names" not in ev, without("committed_at"), "COMMITTED_AT_REQUIRED"),
    ("the commit's time without a zone", "close", COMMITTED, put("committed_at", lambda v, op: v[:19]), "COMMITTED_AT_NOT_READ"),
    ("the commit's time in 12 hours", "close", COMMITTED, put("committed_at", lambda v, op: v[:10] + " 09:41:07 AM"), "COMMITTED_AT_NOT_READ"),
    ("the commit's time in Los Angeles written as UTC", "close", COMMITTED, put("committed_at", shifted(hours=-8)), "COMMITTED_AT_NOT_AFTER_THE_BEGIN"),
    ("the commit's time a day later", "close", COMMITTED, put("committed_at", shifted(days=1)), "COMMITTED_AT_AFTER_THE_READBACK"),
    # one row of a service
    ("a deployment that failed", "begin", RUNS_NOW, put("services", "ledger", "deployment_status", "FAILED"), "IMAGES_BEFORE_NOT_RUNNING"),
    ("the status forgotten", "begin", RUNS_NOW, without("services", "ledger", "deployment_status"), "IMAGES_BEFORE_SCHEMA"),
    ("the neighbour's digest", "both", rows("image_sha256"), neighbours("image_sha256"),
     "IMAGE_DIGEST_OF_TWO_SERVICES REPOINT_IMAGE_CHANGED READBACK_IMAGE_NOT_REPOINT_IMAGE READBACK_LEDGER_NOT_OWNER_IMAGE"),
    ("the neighbour's id and time", "both", rows("deployment_id"), neighbours("deployment_id", "deployment_created_at"),
     "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT"),
    ("the neighbour's whole row", "both", rows("deployment_id"), put("services", "ledger", lambda row, op: op.last["services"]["detection"]),
     "IMAGE_DIGEST_OF_TWO_SERVICES READBACK_DEPLOYMENT_IDS_NOT_DISTINCT READBACK_IMAGE_NOT_REPOINT_IMAGE READBACK_LEDGER_NOT_OWNER_IMAGE"),
    ("half of an id", "both", rows("deployment_id"), put("services", "ledger", "deployment_id", lambda v, op: v[:18]), "READBACK_DEPLOYMENT_ID"),
    ("a typo in the digest", "close", READ_BACK, put("services", "ledger", "image_sha256", typo), "READBACK_IMAGE_NOT_REPOINT_IMAGE"),
    ("another commit", "both", rows("deployment_commit"), put("services", "ledger", "deployment_commit", typo),
     "IMAGES_BEFORE_COMMIT REPOINT_COMMIT READBACK_NOT_PRODUCTION_569b029"),
    ("the row read before the begin", "close", READ_BACK, put("services", "ledger", "captured_at", shifted(minutes=-10)), "DEPLOYMENT_CREATED_AFTER_READBACK"),
    ("made after it was read", "both", rows("deployment_created_at"), put("services", "ledger", "deployment_created_at", shifted(minutes=30)),
     "DEPLOYMENT_CREATED_AT_CHANGED DEPLOYMENT_CREATED_AFTER_READBACK"),
    ("one service forgotten in the rows", "both", rows("deployment_id"), without("services", "ledger"),
     "IMAGES_BEFORE_SERVICE_SET REPOINT_SERVICE_SET READBACK_SERVICE_SET"),
    # the repoint
    ("another place of the Ledger's log", "begin", keys("ledger_log_path"), put("ledger_log_path", "/data/other.jsonl"), "LEDGER_LOG_PATH_NOT_THE_PLANS"),
    ("before forgotten", "close", THE_REPOINT, without("services", "ledger", "before"), "REPOINT_SCHEMA"),
    ("before and now swapped", "close", THE_REPOINT, swapped, "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST"),
    ("a setting of the Ledger changed", "close", keys("ledger"), put("ledger", "settings_changed", ["replicas"]), "LEDGER_SETTINGS_CHANGED"),
    ("a variable of the Ledger is gone", "close", keys("ledger"), put("ledger", "variable_names", lambda v, op: v[1:]), "LEDGER_VARIABLES_CHANGED"),
    # what is staged
    ("something else is staged", "both", keys("unrelated_staged_changes"), put("unrelated_staged_changes", 1),
     "REPOINT_STAGED_MISMATCH STAGED_MISMATCH COMMISSION_STAGED_MISMATCH"),
    ("he looked and it does not match", "close", keys("readback_matches_frozen_plan"), put("readback_matches_frozen_plan", False), "STAGED_MISMATCH"),
    ("a service too many", "close", keys("staged_services"), put("staged_services", lambda v, op: [*v, "orchestrator"]),
     "STAGED_SERVICES_NOT_FROZEN_PHASE SECRET_COMMIT_SERVICES_NOT_WRITER_STATE STAGED_SCHEMA"),
    ("a name of the writer forgotten", "close", keys("staged_names"), put("staged_names", lambda v, op: v[1:]), "SECRET_COMMIT_NAMES_NOT_WRITER_STATE"),
    # exports
    ("a service missing in the export", "both", an_export, put("services", lambda v, op: v[1:]), "BASELINE_INCONSISTENT"),
    ("the export of another project", "both", an_export, put("environment", "project", "id", OTHER_ID),
     "BASELINE_TARGET_NOT_FROZEN ADOPT_NOT_PLAN_TARGET CONVERGE_NOT_PLAN_TARGET INVENTORY_NOT_PLAN_TARGET "
     "SECRET_COMMIT_EXPORT_NOT_PLAN_TARGET COMMISSION_EXPORT_NOT_PLAN_TARGET"),
    ("the export of another environment", "both", an_export, put("environment", "environment", "id", OTHER_ID),
     "BASELINE_TARGET_NOT_FROZEN ADOPT_NOT_PLAN_TARGET CONVERGE_NOT_PLAN_TARGET INVENTORY_NOT_PLAN_TARGET "
     "SECRET_COMMIT_EXPORT_NOT_PLAN_TARGET COMMISSION_EXPORT_NOT_PLAN_TARGET"),
    ("a service is down at the end", "close", keys("end_state_export"),
     put("end_state_export", lambda e, op: in_export("legal", lambda s: s["latestDeployment"].update(status="CRASHED"))(e, op)), "SERVICE_NOT_RUNNING"),
    ("a variable nobody planned", "both", an_export, in_export("finance", lambda s: s["variableNames"].append("DEBUG")),
     "BASELINE_DRIFT ADOPT_INCOMPLETE CONVERGE_BEGIN_DRIFT INVENTORY_NOT_CONVERGED SECRET_COMMIT_DRIFT COMMISSION_DRIFT"),
    ("a start command nobody planned", "both", an_export, in_export("orchestrator", lambda s: s["config"]["deploy"].update(startCommand="sleep 9")),
     "BASELINE_DEPLOY_DRIFT ADOPT_INCOMPLETE CONVERGE_BEGIN_DRIFT INVENTORY_NOT_CONVERGED SECRET_COMMIT_DRIFT COMMISSION_DRIFT"),
    # one step each
    ("the coordinator does not answer yet", "close", keys("through_the_coordinator"), put("through_the_coordinator", 503), "COORDINATOR_DOES_NOT_ANSWER"),
    ("a check of the list forgotten", "close", keys("checked"), put("checked", lambda v, op: v[1:]), "ATTESTATION_CHECKS_NOT_STEP"),
    ("FAIL written in the file of a PASS", "close", keys("checked"), put("result", "FAIL"), "ATTESTATION_INCOMPLETE"),
    ("the e-mail did not come", "close", keys("matching_email_received"), put("matching_email_received", False), "CRASH_EMAIL_NOT_PROVEN"),
    ("the crash of another service", "close", keys("matching_email_received"), put("service", "observer"), "CRASH_TARGET_NOT_APPROVED"),
    ("another time of the first run", "close", keys("trigger_launch_enabled"), put("first_due_utc_seconds", lambda v, op: v + 3600), "FIRST_DUE_INVALID"),
    ("the schedule not switched on", "close", keys("trigger_launch_enabled"), put("trigger_launch_enabled", "0"), "SCHEDULE_READBACK"),
    ("the start command of the one-shot still there", "close", keys("start_command_readback"), put("start_command_readback", "sleep 9"),
     "COMMISSION_START_COMMAND_NOT_RESTORED"),
    ("one pass of the commissioning only", "close", keys("start_command_readback"), put("passes", lambda v, op: v[:1]), "COMMISSION_RESTART_PROOF"),
    ("a store too large", "close", keys("stores"), put("stores", "seo", "source_bytes", 10 ** 9), "CAPACITY_HOLD"),
    ("a store not measured", "close", keys("stores"), without("stores", "seo"), "CAPACITY_ALL_FIVE_STORES_REQUIRED"),
    ("one value of the plan not set", "close", keys("converged_values"), put("converged_values", "roles", "legal", "PORT", "8080"), "CONVERGE_VALUE"),
)
# (what he does, before the begin or before the close, the command, the refusals)
COMMANDS = (
    ("the next step first", "begin", lambda op, step, files: op.command("begin", op.next_step), "PREVIOUS_STEP_NOT_PASS UNKNOWN_STEP"),
    ("closed before it is begun", "begin", lambda op, step, files: op.command("close", step, "--result", "PASS"), "STEP_NOT_OPEN"),
    ("a step that does not exist", "begin", lambda op, step, files: op.command("begin", step + "x"), "UNKNOWN_STEP"),
    ("another plan file", "begin", lambda op, step, files: op.begin(step, files, plan=op.root / "no-plan.json"), "PLAN_UNREADABLE"),
    ("another run directory", "begin", lambda op, step, files: op.begin(step, files, run=op.root / "no-run"), "RUN_DIR_MODE_0700"),
    ("the files forgotten", "begin", lambda op, step, files: op.begin(step, []) if files else "NONE_ASKED", "PRE_EVIDENCE_REQUIRED"),
    ("the file of the step before", "begin", lambda op, step, files: op.begin(step, [(o, op.before) for o, _ in files]) if files and op.before else "NONE_ASKED",
     "IMAGES_BEFORE_SCHEMA CONVERGE_NOT_FRESH BASELINE_SCHEMA THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE"),
    ("a phrase typed wrongly", "begin", lambda op, step, files: op.mistyped(lambda: op.begin(step, files)), "NOT_APPROVED"),
    ("the keychain locked", "begin", lambda op, step, files: op.without_a_key(lambda: op.begin(step, files)), "KEYSTORE_READ_FAILED"),
    ("begun twice", "close", lambda op, step, ev: op.begin(step, op.given_at_begin), "STEP_ALREADY_BEGUN_NO_RETRY"),
    ("closed without a file", "close", lambda op, step, ev: op.close(step, None), "EVIDENCE_REQUIRED"),
    ("the result in small letters", "close", lambda op, step, ev: op.close(step, ev, result="pass"), "RESULT"),
    ("the file of the begin", "close", lambda op, step, ev: op.close(step, op.given_at_begin[0][1]) if op.given_at_begin else "NONE_ASKED",
     "REPOINT_SCHEMA COMMITTED_AT_REQUIRED SECRET_COMMIT_SCHEMA"),
    ("a phrase typed wrongly", "close", lambda op, step, ev: op.mistyped(lambda: op.close(step, ev)), "NOT_APPROVED"),
    ("the keychain locked", "close", lambda op, step, ev: op.without_a_key(lambda: op.close(step, ev)), "KEYSTORE_READ_FAILED"),
)


def now_in_both(ev, op):
    """The row of now in both places."""
    ev = copy.deepcopy(ev)
    row = ev["services"]["ledger"]
    row["before"].update(deployment_id=row["deployment_id"], deployment_created_at=row["deployment_created_at"])
    return ev


def before_the_commit(*path):
    return lambda ev, op: put(*path, h.moved(ev["committed_at"], -1))(ev, op)


def deployed_after_the_guard(export, op):
    return in_export("compliance", lambda s: s["latestDeployment"].update(id=str(uuid.uuid4()), at=h.moved(op.guard["captured_at"], 1)))(export, op)


# Mistakes that a99f1d9e accepts and that items A and C of round 22 refuse (rules 3-7, 10, 12, 33): (what he does, the step, "begin" or "close", the number of the file, the file).
# One for each step, because an accepted one closes or begins it.
OWED = (
    ("K4: a baseline with a deployment older than the plan's", "baseline", "close", 0,
     in_export("legal", lambda s: s["latestDeployment"].update(id=str(uuid.uuid4()), at=h.moved(s["latestDeployment"]["at"], -3600)))),
    ("K13: a deployment made after the begin given as the one before", "production-branch-repoint", "close", 0, now_in_both),
    ("K1: the values read before the commit", "closed-configuration", "close", 0, before_the_commit("converged_values", "captured_at")),
    ("K2: Compliance deployed again after the guard was read", "secret-commit", "begin", 1, deployed_after_the_guard),
    ("K3: the live names read before the commit", "secret-commit", "close", 0, before_the_commit("live_names_captured_at")),
    ("K30: the one-shot begun while the Ledger is down", "compliance-commission", "begin", 1, in_export("ledger", lambda s: s["latestDeployment"].update(status="CRASHED"))),
    ("K34: the clock an hour behind the last record", "owner-limits", "begin", None, None),
    ("K14: the time of the commit without the seconds", "owner-activation:legal", "close", 0, put("committed_at", lambda v, op: v[:16] + "Z")),
)
# Those that are still accepted: none since items A and C.
NOT_REFUSED_YET = ()


class HonestSitting(Sitting):
    def test_every_command_passes(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.assertIn("SITTING1_COMPLETE", self.screen)


class Mistakes(Sitting):
    def tried(self, what, act):
        """Refused, nothing recorded, not stopped. The refusal is kept under what he did."""
        no = act()
        if no != "NONE_ASKED":
            self.assertEqual((no is None, self.state()), (False, self.as_it_was), (what, no))
            self.seen[what].add(no.split(":")[0])
            self.count += 1

    def make_them(self, at, step, first, give):
        """Every mistake that fits, at one begin (its files) or one close (its file). give(i, file): the command with the i-th file replaced."""
        for i, x in enumerate(first):
            self.last = x
            for what, where, fits, change, _ in MISTAKES:
                if where in (at, "both") and x is not None and fits(x):
                    self.tried(what, lambda i=i, x=x, change=change: give(i, change(x, self)))

    def read_now(self, step, files, given):
        """Round 27 (item 3): at the two steps with a guard he reads production again before each try, as the screens say: a guard older than a refused one is none. A time that is the mistake stays."""
        if step not in ("secret-commit", "compliance-commission"):
            return given
        read = {json.dumps(x["captured_at"]) for _, x in files}
        now = sr.stamp(self.production.at + dt.timedelta(milliseconds=1))
        return [(o, {**x, "captured_at": now} if type(x) is dict and json.dumps(x.get("captured_at")) in read else x) for o, x in given]

    def test_every_mistake_is_refused_and_costs_nothing(self):
        self.enterContext(rs.parsed_once())
        self.begin_a_sitting()
        self.seen, self.count, self.before = collections.defaultdict(set), 0, None
        self.assertIsNone(self.command("init"))
        for step, self.next_step in zip(STEPS, [*STEPS[1:], "there is none"]):
            files, self.as_it_was = self.files(step), self.state()
            for what, at, act, _ in COMMANDS:
                if at == "begin":
                    self.tried(what + ", begin", lambda act=act: act(self, step, files))
            self.make_them("begin", step, [x for _, x in files], lambda i, x: self.begin(step, self.read_now(step, files, [*files[:i], (files[i][0], x), *files[i + 1:]])))
            self.assertIsNone(self.begin(step, self.read_now(step, files, files)), step)
            if step in h.CLOSED_BY_BEGIN:
                continue
            self.given_at_begin, ev, self.as_it_was = files, self.close_file(step), self.state()
            for what, at, act, _ in COMMANDS:
                if at == "close":
                    self.tried(what + ", close", lambda act=act: act(self, step, ev))
            self.make_them("close", step, [ev], lambda i, x: self.close(step, x))
            self.assertIsNone(self.close(step, ev), step)
            self.before = self.ev(ev)
        self.assertIn("SITTING1_COMPLETE", self.screen)
        want = {what: set(codes.split()) for what, *_, codes in MISTAKES} | {what + ", " + at: set(codes.split()) for what, at, _, codes in COMMANDS}
        self.maxDiff = None
        self.assertEqual(dict(self.seen), want)
        self.assertGreater(self.count, 700)

    def test_what_items_a_and_c_still_owe(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        accepted = []

        def owed(step, at, files, send):
            """Whether a mistake was accepted (then the step is begun, or closed)."""
            for what, s, a, i, change in OWED:
                if (s, a) == (step, at):
                    before, wrong = self.state(), list(files)
                    if i is None:
                        self.clock_ahead -= 3600
                    else:
                        wrong[i] = change(files[i], self)
                    no = send(wrong)
                    self.clock_ahead += 3600 if i is None else 0
                    if no is None:
                        accepted.append(what.split(":")[0])
                        return True
                    self.assertEqual(self.state(), before, (what, no))
            return False
        for step in STEPS:
            files = self.files(step)
            options, given = [o for o, _ in files], [x for _, x in files]
            self.guard = given[0] if given else None
            if not owed(step, "begin", given, lambda xs: self.begin(step, list(zip(options, xs)))):
                self.assertIsNone(self.begin(step, files), step)
            if step not in h.CLOSED_BY_BEGIN:
                ev = self.close_file(step)
                if not owed(step, "close", [ev], lambda xs: self.close(step, xs[0])):
                    self.assertIsNone(self.close(step, ev), step)
        self.assertEqual(tuple(accepted), NOT_REFUSED_YET)


class RealLife(Sitting):
    seed = None

    def sitting(self, seed):
        """(where an honest operator cannot go on, or None; the refusals on the way) of one sitting."""
        life = h.events(seed, STEPS)
        self.begin_a_sitting(at=life["at"], clock_ahead=life["clock_ahead"])
        end = h.live(self, STEPS, life, seed)
        return end, self.log

    def one(self):
        self.got = self.sitting(self.seed)


    # The seeds, and what happens in each (numbers of honest_operator.KINDS): together every kind.
    SEEDS = {1: (0, 1, 2, 4, 5, 8), 2: (0, 1, 5, 6, 8), 5: (0, 1, 3, 4, 5, 6, 7)}

    def life(self, seed):
        end, log = self.sitting(seed)
        self.assertIsNone(end, log)
        self.assertEqual({h.KINDS.index(k) for k in self.happened}, set(self.SEEDS[seed]))
        self.assertIn("SITTING1_COMPLETE", self.screen)
        down = [n for n, e in self.production.services.items() if not e["latestDeployment"] or e["latestDeployment"]["status"] != "SUCCESS"]
        self.assertEqual((self.state()[1], down), (False, []))

    def test_the_first(self):
        self.life(sorted(self.SEEDS)[0])

    def test_the_second(self):
        self.life(sorted(self.SEEDS)[1])

    def test_the_third(self):
        self.life(sorted(self.SEEDS)[2])

    def test_every_kind_happens_in_one_of_them(self):
        self.assertEqual((len(self.SEEDS), set().union(*self.SEEDS.values())), (3, set(range(9))))
        self.assertEqual(len(h.KINDS), 9)


def a_life(seed):
    """For the tool (honest_operator.py FIRST LAST): the same sitting with any seed."""
    case, result = RealLife("one"), unittest.TestResult()
    case.seed = seed
    case.run(result)
    for _, trace in result.errors + result.failures:
        return "BROKEN", trace[-1500:]
    return case.got


if __name__ == "__main__":
    unittest.main()
