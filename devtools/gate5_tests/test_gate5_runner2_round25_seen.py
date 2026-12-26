"""Round 25 (item 2f f): refusals that the suite met only below the commands, brought to a screen by whole commands: one sitting, and before each begin and close the wrong files that end in them.
Each is refused with the code written here, has the sentence it must have (runner2_support.on_the_screen), records nothing and stops nothing. Which codes no
command of the suite brings to a screen shows a run of the suite with GATE5_SEEN_CODES=<file>; for those round25_screen reads the source. Synthetic data only."""
import contextlib
import copy
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round22b_operator as op22  # noqa: E402
import writer_binding as wb  # noqa: E402
from table_pins import K  # noqa: E402
from test_gate5_runner2_round22b_operator import in_export, put, raw, service, shifted, without  # noqa: E402

OTHER = op22.OTHER_ID


def export_with(change, *path):
    """The whole export (at this path of the file) changed in place."""
    def go(ev, op):
        ev = copy.deepcopy(ev)
        o = ev
        for k in path:
            o = o[k]
        change(o)
        return ev
    return go


def another_id(of):
    """The id that `of` finds in the export, replaced wherever it stands: a file of another service or volume, and no contradiction in itself."""
    return lambda ev, op: json.loads(json.dumps(ev).replace(of(ev), OTHER))


def latest(name, *path, **what):
    return export_with(lambda e: service(e, name)["latestDeployment"].update(what), *path)


def newer(name, status, **more):
    """A new deployment of this service in the export, in this state."""
    return lambda ev, op: in_export(name, lambda s: s.update(latestDeployment={"id": OTHER, "at": h.moved(ev["captured_at"], -1), "status": status, **more}))(ev, op)


def commit(which):
    return lambda ev, op: {**ev, "main_merge_commit": rs.merge_fixture()[which]}


def of_the_begin(ev, op):
    return {**ev, "converged_export": {**dict(op.given_at_begin)["--evidence"], "captured_at": ev["converged_export"]["captured_at"]}}


def right_after_the_begin(ev, op):
    """The commit one second after the begin and the values read one second later: too near to tell the two clocks apart."""
    begun = op.chain()[-1]["at"]
    return put("converged_values", "captured_at", h.moved(begun, 2))({**ev, "committed_at": h.moved(begun, 1)}, op)


# step, begin or close, which of its files, the refusal up to its first colon, the change
WRONG = (
    ("baseline", "close", 0, "BASELINE_SERVICE_ID_DRIFT", another_id(lambda e: service(e, "orchestrator")["service"]["id"])),
    ("baseline", "close", 0, "BASELINE_VOLUME_ATTACHMENT_DRIFT", another_id(lambda e: service(e, "legal")["service"]["id"])),
    ("baseline", "close", 0, "BASELINE_VOLUME_ID_DRIFT", another_id(lambda e: service(e, "legal")["volumes"][0]["id"])),
    ("baseline", "close", 0, "BASELINE_VARIABLE_NAME", in_export("legal", lambda s: s["variableNames"].append("lower"))),
    ("baseline", "close", 0, "BASELINE_VARIABLE_NAME_DUPLICATE", in_export("legal", lambda s: s["variableNames"].append(s["variableNames"][0]))),
    ("baseline", "close", 0, "BASELINE_VARIABLE_NAMES_TOO_MANY", in_export("legal", lambda s: s["variableNames"].extend("N%d" % i for i in range(5000)))),
    ("baseline", "close", 0, "BASELINE_EPHEMERAL", put("environment", "environment", "isEphemeral", True)),
    ("baseline", "close", 0, "BASELINE_PORTAL_NOT_EMPTY", in_export("client-portal", lambda s: s["variableNames"].append("PORT"))),
    ("baseline", "close", 0, "DEPLOYMENT_STATUS_NOT_KNOWN", latest("legal", status="HUNG")),
    ("baseline", "close", 0, "VOLUME_FACTS", put("environment", "volumes", lambda v, op: [{**x, "sizeMB": 1} for x in v])),
    ("baseline", "close", 0, "JSON_TOO_DEEP", raw('{"a": ' + "[" * 70 + "]" * 70 + "}")),
    ("baseline", "close", 0, "EVIDENCE_KEY_COLLISION", raw('{"a\\u0301": 1, "\\u00e1": 1}')),
    ("baseline", "close", 0, "EVIDENCE_TOO_LARGE", raw(" " * 2_100_000)),
    ("baseline", "close", 0, "EVIDENCE_TOO_MANY_VALUES", raw('{"a": [' + "0," * 400_000 + "0]}")),
    ("baseline", "close", 0, "BASELINE_STAGED", put("environment", "staged", True)),
    ("baseline", "close", 0, "EVIDENCE_MAY_CONTAIN_SECRET", in_export("legal", lambda s: s["config"]["deploy"].update(startCommand="run --token=abcdefghijklmnopqrstuvwxyz0123456789"))),
    ("production-branch-repoint", "begin", 0, "IMAGE_DIGEST", put("services", "ledger", "image_sha256", "sha256:x")),
    ("production-branch-repoint", "begin", 0, "DEPLOYMENT_CREATED_AT_INVALID", put("services", "ledger", "deployment_created_at", "yesterday")),
    ("production-branch-repoint", "close", 0, "REPOINT_SOURCE", put("services", "ledger", "source_branch", "main")),
    ("production-branch-repoint", "close", 0, "LEDGER_SCHEMA", put("ledger", {})),
    ("production-branch-repoint", "close", 0, "LEDGER_VOLUME_CHANGED", put("ledger", "volume_id", OTHER)),
    ("production-branch-repoint", "close", 0, "DEPLOYMENT_CREATED_AT_INVALID", put("services", "ledger", "before", "deployment_created_at", "yesterday")),
    ("merge", "close", 0, "READBACK_CAPTURED_AT_INVALID", put("services", "ledger", "captured_at", "yesterday")),
    ("merge", "close", 0, "MERGE_COMMIT_IS_REVIEWED_HEAD", commit(2)),
    ("merge", "close", 0, "MERGE_COMMIT_NOT_ON_MAIN", commit(1)),
    ("new-resources", "close", 0, "ADOPT_INCOMPLETE", in_export("legal", lambda s: s["variableNames"].pop())),
    ("closed-configuration", "begin", 0, "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST", lambda ev, op: latest("ledger", id=op.before_it["deployment_id"], at=op.before_it["deployment_created_at"])(ev, op)),
    ("closed-configuration", "begin", 0, "COMPLIANCE_HAS_NOT_ENDED_ITS_START", newer("compliance", "DEPLOYING")),
    ("closed-configuration", "begin", 0, "COMPLIANCE_RUNS_BEFORE_COMMISSIONING", newer("compliance", "SUCCESS")),
    ("closed-configuration", "begin", 0, "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD", newer("compliance", "FAILED")),
    ("closed-configuration", "close", 0, "CONVERGE_INCOMPLETE", of_the_begin),
    ("closed-configuration", "close", 0, "CONVERGE_FIRST_DUE_NOT_READ_BACK", put("converged_values", "roles", "observer", "BACKUP_FIRST_DUE_UTC_SECONDS", "1")),
    ("closed-configuration", "close", 0, "CONVERGE_VALUES_SCHEMA", put("converged_values", "roles", {})),
    ("closed-configuration", "close", 0, "CONVERGED_VALUES_NOT_AFTER_BEGIN", right_after_the_begin),
    ("closed-configuration", "close", 0, "COMMITTED_AT_SERVICES", put("committed_at", lambda v, op: {"legal": v})),
    ("secret-provision", "begin", 0, "BASELINE_STAGED", put("environment", "staged", True)),
    ("secret-commit", "begin", 0, "COMPLIANCE_IS_STILL_STARTING", put("compliance_deployments", 0, lambda v, op: {"deployment_status": "BUILDING", "stopped_at": ""})),
    ("compliance-commission", "begin", 0, "GUARD_AND_EXPORT_DISAGREE", put("compliance_deployments", lambda v, op: v[-1:])),
    ("secret-commit", "begin", 0, "THIS_IS_THE_GUARD_OF_compliance-commission", lambda ev, op: {**ev, "unrelated_staged_changes": 0, "staged_on_compliance": {}}),
    ("secret-commit", "begin", 1, "THE_EXPORT_FILE_IS_GUARD_EVIDENCE", lambda ev, op: dict(op.given_now)["--evidence"]),
    ("secret-commit", "close", 0, "SECRET_COMMIT_LIVE_NAMES_SERVICES", put("live_variable_names", {})),
    ("secret-commit", "close", 0, "SECRET_COMMIT_LIVE_NAMES", put("live_variable_names", "legal", lambda v, op: v[1:])),
    ("compliance-commission", "begin", 0, "COMMISSION_GUARD_COMPLIANCE_NAMES", put("compliance_variable_names", lambda v, op: [*v, "ONE_MORE"])),
    ("compliance-commission", "begin", 0, "THIS_IS_THE_GUARD_OF_secret-commit", lambda ev, op: {k: v for k, v in ev.items() if k not in ("unrelated_staged_changes", "staged_on_compliance")}),
    ("compliance-commission", "begin", 0, "COMMISSION_LEDGER_URL_NOT_STAGED", without("staged_on_compliance", "LEDGER_SERVICE_URL")),
    ("compliance-commission", "begin", 0, "COMMISSION_START_COMMAND_NOT_STAGED", put("staged_on_compliance", "start_command", "sleep 9")),
    ("compliance-commission", "close", 0, "COMMISSION_NOT_CLOSED", put("state", "OPEN")),
    ("compliance-commission", "close", 0, "DEPLOYMENT_STATUS_IS_NOT_PROOF", put("deployment_status", "SUCCESS")),
    ("compliance-commission", "close", 0, "COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN", lambda ev, op: {**ev, "log_sha256": ev["seed_sha256"]}),
    ("ledger-switch", "close", 0, "LEDGER_SWITCH_SCHEMA", put("compliance_variable_names", {})),
    ("ledger-switch", "close", 0, "LEDGER_SWITCH_COMPLIANCE_NAMES", put("compliance_variable_names", lambda v, op: v[1:])),
    ("routing", "close", 0, "READBACK_REPLAYED", lambda ev, op: put("services", "stripe-gateway", {**ev["services"]["stripe-gateway"], **op.first_rows["stripe-gateway"]})(ev, op)),
    ("control-activation", "close", 0, "SEO_KILL_SWITCH_NOT_ENGAGED", put("seo_capabilities_by_env", lambda v, op: v[1:])),
    ("control-activation", "close", 0, "COORDINATOR_DOES_NOT_ANSWER", put("through_the_coordinator", 503)),
    ("control-activation", "close", 0, "ALERT_RECEIPT_REUSED", lambda ev, op: {**ev, "alert_delivery_receipt_id": op.first_rows["ledger"]["deployment_id"]}),
    ("control-activation", "close", 0, "ALERT_RECEIPT_INVALID", put("alert_delivery_receipt_id", "")),
    ("crash-notification", "close", 0, "CRASH_DEPLOYMENT_ID", put("deployment_id", "x")),
    ("crash-notification", "close", 0, "READBACK_ID_OF_OTHER_SERVICE", lambda ev, op: {**ev, "deployment_id": op.first_rows["ledger"]["deployment_id"]}),
    ("capacity", "close", 0, "CAPACITY_PORTAL_HEALTH_ADDRESS", put("portal_health_read_from", "rehearsal.example.com")),
    ("capacity", "close", 0, "PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ", put("portal_health_read_from", "https://other.example.com/health")),
    ("capacity", "close", 0, "NOT_DEPLOYED", export_with(lambda e: service(e, "legal").update(latestDeployment=None), "end_state_export")),
    ("capacity", "close", 0, "SERVICE_NOT_RUNNING_YET", latest("legal", "end_state_export", status="DEPLOYING")),
    ("capacity", "close", 0, "NOT_DEPLOYED_SINCE", lambda ev, op: latest("ledger", "end_state_export", id=OTHER, at="2026-11-01T03:07:31.582Z")(ev, op)),
    ("capacity", "close", 0, "CAPACITY_NONNEGATIVE_BYTE_COUNTS_REQUIRED", put("stores", "seo", "source_bytes", -1)),
    ("capacity", "close", 0, "CAPACITY_STORE_MEASUREMENT_SCHEMA", put("stores", "seo", {})),
    ("capacity", "close", 0, "CAPACITY_EMPTY_MEASUREMENT", put("stores", "seo", "source_bytes", 0)),
    ("capacity", "close", 0, "IMAGE_DIGEST_OF_ANOTHER_SERVICE", lambda ev, op: export_with(lambda e: service(e, "client-portal")["config"]["source"].update(
        image=service(e, "client-portal")["config"]["source"]["image"].split("@")[0] + "@sha256:" + op.production.digest("ledger")), "end_state_export")(ev, op)),
)


class ToAScreen(op22.Sitting):
    def one(self, code, act):
        before = self.state()
        got = act()
        self.assertEqual(self.state(), before, (code, got))
        self.got.append((code, (got or "ACCEPTED").split(":")[0], got))

    def test_wrong_files(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        self.got, self.first_rows = [], {}
        for step in op22.STEPS:
            files = self.given_now = self.files(step)
            if step == "baseline":
                self.one("STEP_TAKES_NO_PRE_EVIDENCE", lambda: self.command("begin", step, "--evidence", self.ev({})))
                self.one("STEP_TAKES_NO_PRODUCTION_EXPORT", lambda: self.command("begin", step, "--production-export", self.ev({})))
                self.one("ADMISSION_NOT_IN_SITTING1", lambda: self.command("begin", "admission"))
            if step == "secret-provision":
                inventory = self.ev(files[0][1])
                for code, text in (("BINDING_REQUIRED", None), ("BINDING_MALFORMED", "{"), ("BINDING_NOT_UTF8", b"\xff"), ("BINDING_DUPLICATE_KEY", '{"a": 1, "a": 1}'), ("BINDING_INVALID", "{}")):
                    b = self.root / "wrong-binding.json"
                    b.write_bytes(text if type(text) is bytes else (text or "").encode())
                    self.one(code, lambda b=b, text=text: self.command("begin", step, "--evidence", inventory, *(["--binding", str(b)] if text is not None else [])))
            if step == "compliance-commission":
                self.one("COMMISSION_EXPORT_REQUIRED", lambda: self.begin(step, files[:1]))
            for s, at, i, code, change in WRONG:
                if (s, at) == (step, "begin"):
                    if step in ("secret-commit", "compliance-commission"):  # round 28: a file that left a record counts from then on: the next one is read after it
                        self.production.wait(seconds=2)
                        files = self.given_now = self.files(step)
                    self.one(code, lambda: self.begin(step, [*files[:i], (files[i][0], change(files[i][1], self)), *files[i + 1:]]))
            if step in ("secret-commit", "compliance-commission"):  # round 28: after files that left a record the guard is read again
                self.production.wait(seconds=2)
                files = self.given_now = self.files(step)
            self.assertIsNone(self.begin(step, files), step)
            if step in h.CLOSED_BY_BEGIN:
                continue
            self.given_at_begin, ev = files, self.close_file(step)
            for s, at, _, code, change in WRONG:
                if (s, at) == (step, "close"):
                    self.one(code, lambda: self.close(step, change(ev, self)))
            self.assertIsNone(self.close(step, ev), step)
            if step == "production-branch-repoint":
                self.before_it = ev["services"]["ledger"]["before"]
                self.first_rows = {n: {k: x[k] for k in ("deployment_id", "deployment_created_at")} for n, x in ev["services"].items()}
        self.maxDiff = None
        self.assertEqual([x for x in self.got if x[0] != x[1]], [])


def decided(change):
    """The file of decisions with its first row changed."""
    def go(o):
        change(o["decisions"][0])
        return json.dumps(o)
    return go


DECISIONS = (  # what stands in open_decisions.json at the freeze
    ("DECISIONS_TOO_LARGE", lambda o: " " * 5_000_000), ("DECISIONS_NOT_UTF8", lambda o: b"\xff"), ("DECISIONS_MALFORMED", lambda o: "{"), ("DECISIONS_NOT_AN_OBJECT", lambda o: "[]"),
    ("DECISIONS_DUPLICATE_KEY", lambda o: '{"a": 1, "a": 1}'), ("DECISIONS_NON_FINITE_NUMBER", lambda o: '{"a": NaN}'), ("DECISIONS_TOO_DEEP", lambda o: '{"a": ' + "[" * 70 + "]" * 70 + "}"),
    ("DECISIONS_BAD_CHARACTER", lambda o: json.dumps({**o, "x\u200b": 1})), ("DECISIONS_SCHEMA", lambda o: json.dumps({**o, "decisions": {}})), ("DECISIONS_EMPTY", lambda o: json.dumps({**o, "decisions": []})),
    ("DECISIONS_ID", decided(lambda r: r.update(id="x"))), ("DECISIONS_BLOCKS_NOT_A_STEP", decided(lambda r: r.update(blocks=["lunch"]))),
    ("DECISIONS_BLOCKS_EMPTY", decided(lambda r: r.update(status="FOUNDER_CONFIRMATION_REQUIRED", blocks=[]))), ("DECISIONS_TEXT_CHARACTER", decided(lambda r: r.update(question="caf\u00e9"))),
    ("DECISIONS_TEXT_FORM", decided(lambda r: r.update(question=" two  blanks"))), ("DECISIONS_ADMISSION_CHANGES", decided(lambda r: r.update(admission_changes=[]))),
    ("DECISIONS_DUPLICATE_ID", lambda o: json.dumps({**o, "decisions": o["decisions"] + o["decisions"][:1]})))
PLANS = (  # what stands in the plan file at init
    ("PLAN_MALFORMED", lambda p: "{"), ("PLAN_NOT_UTF8", lambda p: b"\xff"), ("PLAN_NOT_AN_OBJECT", lambda p: "[]"), ("PLAN_DUPLICATE_KEY", lambda p: '{"a": 1, "a": 1}'),
    ("PLAN_BAD_CHARACTER", lambda p: json.dumps({**p, "x\u200b": 1}, ensure_ascii=False)), ("FROZEN_PLAN", lambda p: json.dumps({**p, "kind": "lunch"})),
    ("PLAN_TARGET", lambda p: json.dumps({**p, "target": {}})), ("PLAN_REVIEWED_HEAD_NOT_PINNED", lambda p: json.dumps({**p, "reviewed_head_commit": None})), ("PLAN_INPUT_SET", lambda p: json.dumps({**p, "input_sha256": {}})),
    ("PLAN_TOO_LARGE", lambda p: " " * 5_000_000))


class BeforeTheSitting(op22.Sitting):
    """init, freeze_plan.py and writer_binding.py: the commands whose wrong files are the plan, the decisions and the exports."""

    def refusal(self, act):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(ValueError) as e:
            act()
        self.assertIsNone(rs.on_the_screen(e.exception, [], []))  # these two programs have the same maker of the screen (credential_plan.screen)
        return str(e.exception).split(":")[0]

    def test_the_plan_the_decisions_and_the_exports(self):
        self.begin_a_sitting()
        private = self.root / ".codex/private"
        private.mkdir(parents=True, mode=0o700, exist_ok=True)
        good, got = json.loads(self.plan.read_text()), []
        for code, text in PLANS:
            x = text(good)
            bad = self.root / "bad-plan.json"
            bad.write_bytes(x if type(x) is bytes else x.encode())
            got.append((code, (self.command("init", plan=bad) or "ACCEPTED").split(":")[0]))
        self.assertEqual(([x for x in got if x[0] != x[1]], (self.run / "manifest.json").exists()), ([], False))
        for code, where in (("RUN_DIR_MUST_BE_PRIVATE", Path("/run-of-nobody")), ("RUN_DIR_IS_THE_RUNNERS_OWN", self.root / ".gate5-stops"), ("RUN_DIR_MODE_0700", self.root / "not-there")):
            got.append((code, (self.command("init", run=where) or "ACCEPTED").split(":")[0]))
        base, out, head = self.ev(self.baseline), private / "p.json", ["--reviewed-head", rs.reviewed_head()]
        with patch.dict(os.environ, {"HOME": str(self.root)}):
            for code, argv in (("REVIEWED_HEAD_REQUIRED", [base, out]), ("REVIEWED_HEAD_COMMIT", [base, out, "--reviewed-head", "abc"]), ("OUT_MUST_BE_PRIVATE", [base, self.root / "p.json", *head]),
                               ("OUT_FOLDER_IS_NOT_THERE", [base, private / "no/p.json", *head]), ("OUT_NAME_TOO_LONG", [base, private / ("n" * 201), *head]),
                               ("SITTING1_REQUIRED", [base, out, "--kind", "admission"]), ("SITTING1_ONLY_FOR_ADMISSION", [base, out, *head, "--sitting1", self.root]),
                               ("REVIEWED_HEAD_NOT_FOR_ADMISSION", [base, out, *head, "--kind", "admission", "--sitting1", self.root]),
                               ("BASELINE_MALFORMED", [self.ev(None, raw="{"), out, *head]), ("BASELINE_NOT_UTF8", [self.binary(b"\xff"), out, *head]),
                               ("BASELINE_DUPLICATE_KEY", [self.ev(None, raw='{"a": 1, "a": 1}'), out, *head]), ("BASELINE_NON_FINITE_NUMBER", [self.ev(None, raw='{"a": NaN}'), out, *head]),
                               ("BASELINE_TOO_DEEP", [self.ev(None, raw='{"a": ' + "[" * 70 + "]" * 70 + "}"), out, *head]), ("BASELINE_UNREADABLE", [self.root / "none.json", out, *head]),
                               ("BASELINE_NOT_A_REGULAR_FILE", [self.root, out, *head]), ("BASELINE_MAY_CONTAIN_SECRET", [self.ev(in_export("legal", lambda s: s["config"]["deploy"].update(
                                   startCommand="run --token=abcdefghijklmnopqrstuvwxyz0123456789"))(self.baseline, self)), out, *head])):
                got.append((code, self.refusal(lambda argv=argv: fp.main([str(x) for x in argv]))))
            real, rows = fp.parse_decisions, json.loads((TESTS.parents[1] / "deploy/gate5/open_decisions.json").read_text())
            for code, text in DECISIONS:
                x = text(copy.deepcopy(rows))
                with patch.object(fp, "parse_decisions", lambda data, x=x: real(x if type(x) is bytes else x.encode())):
                    got.append((code, self.refusal(lambda: fp.main([base, str(out), *head]))))
            for code, files in self.bindings():
                got.append((code, self.refusal(lambda files=files: wb.main([*[x if type(x) is str else self.ev(x) for x in files], str(private / "b.json")]))))
            self.assertEqual(list(private.iterdir()), [])
        self.maxDiff = None
        self.assertEqual([x for x in got if x[0] != x[1]], [])

    def binary(self, data):
        f = self.root / "binary.json"
        f.write_bytes(data)
        return f

    def bindings(self):
        b = self.baseline
        ids = {"services": {n: service(b, n)["service"]["id"] for n in K.freeze_plan.NEW}, "volumes": {n: service(b, n)["volumes"][0]["id"] for n in K.freeze_plan.NEW_VOLUMES}}
        with_ = lambda change: change(b, self)  # noqa: E731
        return (("INPUT_NOT_READ", [str(self.root / "none.json"), ids, b]), ("INPUT_IS_NO_JSON", [b, self.ev(None, raw="{"), b]), ("INPUT_NOT_AN_OBJECT", [b, [], b]), ("INPUT_IS_NO_EXPORT", [b, ids, {}]),
                ("NEW_IDS_NOT_ADOPTED", [b, {**ids, "services": {}}, b]), ("TARGET", [b, ids, with_(put("environment", "project", "id", OTHER))]),
                ("INVENTORY_SERVICE", [b, ids, with_(put("services", lambda v, op: [*v, {**v[0], "service": {"id": OTHER, "name": "lunch"}}]))]),
                ("INVENTORY_INCOMPLETE", [b, ids, with_(put("services", lambda v, op: v[1:]))]), ("ID_MISMATCH", [b, ids, with_(in_export("legal", lambda s: s["service"].update(id=OTHER)))]),
                ("STAGED_CHANGES_PRESENT", [b, ids, with_(in_export("legal", lambda s: s.update(stagedChanges=["PORT"])))]), ("NAMES", [b, ids, with_(in_export("legal", lambda s: s.update(variableNames=[1])))]),
                ("INVENTORY_BASELINE_EPHEMERAL", [b, ids, with_(put("environment", "environment", "isEphemeral", True))]), ("NEW_IDS_BASELINE_EPHEMERAL", [b, with_(put("environment", "environment", "isEphemeral", True)), b]))


if __name__ == "__main__":
    unittest.main()
