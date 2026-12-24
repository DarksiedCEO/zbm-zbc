"""Round 19, class A (brief gate5-runner2-round19.md): what proves that a commit landed. Every id of production a run is shown is
known afterwards with its role; a deployment a step had to make was never seen before and was created after the step's begin;
every list or value that describes production has an instant. The honest evidence comes from the rehearsal's own walk; every wrong
value and every expected refusal is written here. Synthetic data only."""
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
import sitting_runner as sr  # noqa: E402
import oracle_facts as O  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
U = dt.timezone.utc
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
STAGED = ("ledger",)  # the repo-sourced services the writer writes to in the live shape


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def walk(now=None):
    """Every evidence object of an honest sitting: [(step, kind, evidence, the run as it was then, now)]."""
    seen, real = [], sr.verify_facts

    def note(kind, ev, d, frozen, step=None, ctx=None, evidence_sha=None, now=None):
        run = copy.copy(ctx)
        run.chain = sr.Chain(list(ctx.chain), "0" * 64, False)
        run.d = sr.RehearsedDirectory()
        run.d.writer_state = ctx.d.writer_state
        seen.append((step, kind, copy.deepcopy(ev), run, now))
        return real(kind, ev, d, frozen, step=step, ctx=ctx, evidence_sha=evidence_sha, now=now)
    with rs.before_the_merge():
        frozen, git = r18.frozen_with(), sr.PlannedMerge(rs.reviewed_head())
        with patch.object(sr, "verify_facts", note):
            walk.final = sr.rehearse(frozen, git=git, now=now).chain
    return frozen, seen


class Walk(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.patches = rs.merge_patches()
        for p in cls.patches:
            p.start()
        cls.frozen, cls.seen = walk()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()

    def at(self, step, kind):
        return next((copy.deepcopy(ev), run, now) for s, k, ev, run, now in self.seen if (s, k) == (step, kind))

    def verify(self, step, kind, ev, run, now):
        with rs.before_the_merge():
            return refused(sr.verify_facts, kind, ev, run.d, self.frozen, step=step, ctx=run, now=now)

    @staticmethod
    def begun(run, step):
        return next(dt.datetime.fromisoformat(r["at"]) for r in run.chain if (r["step"], r["status"]) == (step, "UNKNOWN"))


ROWS = {  # step -> (kind, services it must have deployed, services whose deployment must be the one seen last)
    "production-branch-repoint": ("repoint", (), ()),
    "merge": ("production_readback", (), FOUR),
    "secret-commit": ("secret_commit", STAGED, ("detection", "orchestrator", "stripe-gateway")),
    "routing": ("routing", FOUR, ()),
    "crash-notification": ("crash", ("backup-trigger",), ())}


class Deployments(Walk):
    def rows(self, kind, ev):
        return {ev["service"]: ev} if kind == "crash" else ev["services"]

    def test_the_table_names_every_kind_that_shows_a_deployment(self):
        self.assertEqual({(s, k) for s, k, ev, _, _ in self.seen if "deployment_id" in str(ev)},
                         {(s, row[0]) for s, row in ROWS.items()})

    def test_the_honest_rows_pass(self):
        for step, (kind, _, _) in ROWS.items():
            self.assertIsNone(self.verify(step, kind, *self.at(step, kind)), step)

    def test_an_id_that_is_something_else(self):
        """rt-labyrinth r_ids: the ids Railway shows beside the deployment's, one at a time, in every row of every step."""
        t, n = self.frozen["target"], 0
        for step, (kind, _, _) in ROWS.items():
            for service in self.rows(kind, self.at(step, kind)[0]):
                for i, role in ((t["services"][service], "SERVICE"), (t["services"]["legal"], "SERVICE"), (t["volumes"]["ledger"], "VOLUME"),
                                (t["project_id"], "PROJECT"), (t["environment_id"], "ENVIRONMENT")):
                    ev, run, now = self.at(step, kind)
                    self.rows(kind, ev)[service]["deployment_id"] = i
                    n += 1
                    self.assertEqual(self.verify(step, kind, ev, run, now), "ID_IS_A_%s_ID:deployment:%s" % (role, service), step)
        self.assertEqual(n, 5 * 17)

    def test_a_deployment_the_run_was_shown_before(self):
        """rt-revenant p1: every deployment any earlier record shows (the begin export of the same step included)."""
        for step, (kind, new, _) in ROWS.items():
            for service in new:
                ev, run, now = self.at(step, kind)
                seen = [(r["step"], *v) for r in run.chain for n, v in (((r["facts"] or {}).get("ids") or {}).get("deployment") or {}).items()
                        if n == service]
                self.assertGreater(len(seen), 1, (step, service))
                last = {i: st for st, i, _ in seen}
                for st, i, created in seen:
                    ev = copy.deepcopy(ev)
                    self.rows(kind, ev)[service].update(deployment_id=i, deployment_created_at=created)
                    self.assertEqual(self.verify(step, kind, ev, run, now), "READBACK_REPLAYED:%s:%s" % (service, last[i]))

    def test_the_begin_export_of_secret_commit_counts(self):
        ev, run, now = self.at("secret-commit", "secret_commit")
        shown = next(r for r in run.chain if (r["step"], r["status"]) == ("secret-commit", "UNKNOWN"))["facts"]["ids"]["deployment"]
        self.assertEqual(set(shown), {n for n in self.frozen["target"]["services"] if n != "client-portal"})
        ev["services"]["ledger"].update(deployment_id=shown["ledger"][0], deployment_created_at=shown["ledger"][1])
        self.assertEqual(self.verify("secret-commit", "secret_commit", ev, run, now), "READBACK_REPLAYED:ledger:secret-commit")

    def test_created_before_the_begin_or_after_the_readback(self):
        for step, (kind, new, _) in ROWS.items():
            for service in new or FOUR[:1]:
                ev, run, now = self.at(step, kind)
                row, begun = self.rows(kind, ev)[service], self.begun(run, step)
                read = {"repoint": ev, "crash": {"captured_at": ev.get("crashed_at")}}.get(kind, row)["captured_at"]
                late = stamp(dt.datetime.fromisoformat(read) + dt.timedelta(milliseconds=1))
                fresh = str(uuid.uuid4())
                for at, code in ((stamp(begun), "DEPLOYMENT_NOT_AFTER_BEGIN:"), (stamp(begun - dt.timedelta(seconds=30)), "DEPLOYMENT_NOT_AFTER_BEGIN:"),
                                 (stamp(begun + dt.timedelta(milliseconds=1)), None), (read, None), (late, "DEPLOYMENT_CREATED_AFTER_READBACK:"),
                                 ("yesterday", "DEPLOYMENT_CREATED_AT_INVALID:"), (None, "REPOINT_SCHEMA:" if kind == "repoint" else "DEPLOYMENT_CREATED_AT_INVALID:")):
                    row.update(deployment_id=fresh, deployment_created_at=at)
                    if step == "merge":
                        code = {None: "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:", "DEPLOYMENT_NOT_AFTER_BEGIN:": "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:"}.get(code, code)
                    self.assertEqual(self.verify(step, kind, ev, run, now), code and code + service, (step, service, at))

    def test_a_service_the_step_left_alone_keeps_its_deployment(self):
        self.assertEqual({n for n in FOUR if any(w.startswith(n + ".") for w in O.REHEARSED_WRITES)}, set(STAGED))
        ev, run, now = self.at("secret-commit", "secret_commit")
        ev["services"]["detection"].update(deployment_id=str(uuid.uuid4()), deployment_created_at=stamp(self.begun(run, "secret-commit") + dt.timedelta(seconds=1)))
        self.assertEqual(self.verify("secret-commit", "secret_commit", ev, run, now), "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:detection")
        for service in FOUR:
            ev, run, now = self.at("merge", "production_readback")
            old = next(r for r in run.chain if (r["step"], r["status"]) == ("baseline", "PASS"))["facts"]["ids"]["deployment"][service]
            ev["services"][service].update(deployment_id=old[0], deployment_created_at=old[1])  # known, but not the last one
            self.assertEqual(self.verify("merge", "production_readback", ev, run, now), "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST:" + service)
        # the repoint: the baseline's deployment is right too (the commit started no new build)
        ev, run, now = self.at("production-branch-repoint", "repoint")
        shown = next(r for r in run.chain if (r["step"], r["status"]) == ("baseline", "PASS"))["facts"]["ids"]["deployment"]
        for service in FOUR:
            ev["services"][service].update(deployment_id=shown[service][0], deployment_created_at=shown[service][1])
        self.assertIsNone(self.verify("production-branch-repoint", "repoint", ev, run, now))

    def test_one_deployment_has_one_creation_time_and_one_service(self):
        ev, run, now = self.at("merge", "production_readback")
        row = ev["services"]["ledger"]
        at = dt.datetime.fromisoformat(row["deployment_created_at"])
        row["deployment_created_at"] = at.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")  # shown without decimals
        self.assertIsNone(self.verify("merge", "production_readback", ev, run, now))
        row["deployment_created_at"] = stamp(at - dt.timedelta(seconds=1))
        self.assertEqual(self.verify("merge", "production_readback", ev, run, now), "DEPLOYMENT_CREATED_AT_CHANGED:ledger")
        ev, run, now = self.at("merge", "production_readback")
        a, b = ev["services"]["ledger"], ev["services"]["detection"]
        for k in ("deployment_id", "deployment_created_at"):
            a[k], b[k] = b[k], a[k]
        self.assertEqual(self.verify("merge", "production_readback", ev, run, now), "READBACK_ID_OF_OTHER_SERVICE:detection:ledger")
        a["deployment_id"] = b["deployment_id"]
        self.assertEqual(self.verify("merge", "production_readback", ev, run, now), "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT")

    def test_a_receipt_is_no_other_id(self):
        ev, run, now = self.at("control-activation", "staged")
        for i, code in ((self.frozen["target"]["services"]["legal"].upper(), "ID_IS_A_SERVICE_ID:receipt:alert delivery"),
                        (self.frozen["target"]["project_id"], "ID_IS_A_PROJECT_ID:receipt:alert delivery")):
            self.assertEqual(self.verify("control-activation", "staged", {**ev, "alert_delivery_receipt_id": i}, run, now), code)


class EveryId(Walk):
    def test_every_uuid_of_every_evidence_is_known_to_the_registry(self):
        """The enumeration: every UUID-shaped string of the honest evidence of all kinds is one shown_ids returns (or is
        compared with the plan's by its own rule: LEDGER_VOLUME_CHANGED)."""
        kinds = set()

        def uuids(o, path=()):
            if type(o) is dict:
                for k, v in o.items():
                    if K.freeze_plan and type(k) is str and len(k) == 36 and k.count("-") == 4:
                        yield k, path + ("<key>",)
                    yield from uuids(v, path + (k,))
            elif type(o) is list:
                for v in o:
                    yield from uuids(v, path)
            elif type(o) is str and len(o) == 36 and o.count("-") == 4:
                yield o, path
        for step, kind, ev, _, _ in self.seen:
            got = sr.shown_ids(kind, ev)
            shown = {i for _, _, i, _ in got}
            missing = {path for i, path in uuids(ev) if i not in shown} - {("ledger", "volume_id")}
            self.assertEqual(missing, set(), (step, kind))
            kinds.add(kind)
        self.assertEqual(kinds | {"decisions", "writer_state"}, set(K.sitting_runner.EVIDENCE_KINDS))

    def test_everything_shown_is_recorded(self):
        """begin and close: the ids of every accepted export and readback are in the record of that step."""
        final = walk.final
        for step, kind, ev, _, _ in self.seen:
            got = sr.shown_ids(kind, ev)
            shown = {(r, n): i for r, n, i, _ in got if r == "deployment"}
            if shown:
                held = [((r["facts"] or {}).get("ids") or {}).get("deployment", {}) for r in final if r["step"] == step]
                self.assertTrue(any(all(h.get(n, [None])[0] == i for (_, n), i in shown.items()) for h in held), (step, kind))


INSTANT = {  # kind -> {key of the evidence: where its instant is}; '=' the key is an instant; text in brackets: why it needs none
    "baseline": "captured_at", "adopt": "captured_at", "converge": "captured_at", "inventory": "captured_at", "writer_export": "captured_at",
    "decisions": "(typed at this terminal)", "writer_state": "(the writer's own file)", "attest": "(a statement, not a readback)",
    "repoint": "captured_at", "seo_activation": "captured_at", "schedule": "captured_at", "compliance_guard": "captured_at",
    "commission_guard": "captured_at", "crash": "captured_at", "capacity": {"end_state_export": "(its own captured_at, checked by export_for)", "*": "measured_at"}, "routing": {"services": "services.*.captured_at", "*": "captured_at"},
    "production_readback": {"services": "services.*.captured_at", "result": "(a statement)", "checked": "(a statement)",
                            "main_merge_commit": "(checked with local git)", "reviewed_head_commit": "(the plan's)"},
    "staged": {"converged_export": "(its own captured_at, checked by export_for)", "converged_values": "(its own captured_at, checked by converge_values)",
               "*": "captured_at"},
    "secret_commit": {"services": "services.*.captured_at", "live_variable_names": "live_names_captured_at", "live_names_captured_at": "=", "*": "captured_at"},
    "ledger_switch": {"compliance_variable_names": "compliance_names_captured_at", "compliance_names_captured_at": "=", "*": "captured_at"},
    "commission": {"start_command_readback": "start_command_captured_at", "start_command_captured_at": "=",
                   "*": "(the program's output: it carries no capture time; the one-shot runs once per store)"}}


class EveryInstant(Walk):
    def test_every_list_or_value_that_describes_production_has_an_instant(self):
        self.assertEqual(set(INSTANT), set(K.sitting_runner.EVIDENCE_KINDS))
        used = {k: set() for k in INSTANT}
        for _, kind, ev, _, _ in self.seen:
            row = INSTANT[kind]
            for key in ev if type(ev) is dict else ():
                where = row if type(row) is str else row.get(key, row.get("*"))
                self.assertIsNotNone(where, (kind, key, "a new key: name its instant"))
                if where != "=" and not where.startswith("("):
                    used[kind].add(where)
        for kind, row in K.sitting_runner.EVIDENCE_KINDS.items():
            self.assertEqual(used[kind], set(row.fields), kind)  # each named instant is one the gate checks, and no other

    def test_the_new_ones_are_after_the_begin(self):
        for step, kind, key, code in (("secret-commit", "secret_commit", "live_names_captured_at", "READBACK_NOT_FRESH"),
                                      ("compliance-commission", "commission", "start_command_captured_at", "COMMISSION_NOT_FRESH")):
            ev, run, now = self.at(step, kind)
            ev[key] = stamp(self.begun(run, step))
            self.assertEqual(self.verify(step, kind, ev, run, now), code)


class GuardNames(Walk):
    def test_the_commission_guard_lists_all_of_compliance(self):
        """rt-gremlin partial_guard."""
        ev, run, now = self.at("compliance-commission", "commission_guard")
        self.assertIsNone(self.verify("compliance-commission", "commission_guard", ev, run, now))
        names = ev["compliance_variable_names"]
        legal = ["COMPLIANCE_LEGAL_CALLER_TOKEN", "COMPLIANCE_LEGAL_TOKEN"]
        for bad in [legal, names + ["NEW_NAME"], *([n for n in names if n != x] for x in names if x not in legal and not x.startswith("RAILWAY_"))]:
            self.assertEqual(self.verify("compliance-commission", "commission_guard", {**ev, "compliance_variable_names": bad}, run, now),
                             "COMMISSION_GUARD_COMPLIANCE_NAMES")
        self.assertIsNone(self.verify("compliance-commission", "commission_guard", {**ev, "compliance_variable_names": names + ["RAILWAY_X"]}, run, now))


if __name__ == "__main__":
    unittest.main()
