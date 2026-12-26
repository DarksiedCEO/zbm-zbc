"""Round 19, class D (brief gate5-runner2-round19.md; approved by Andre 2026-12-23): sitting 1 ends with proof of its own end
state; the admission plan is frozen against it and the admission baseline is compared with it; a change passes only if a RESOLVED
decision names exactly that service, field and new value. Synthetic data only."""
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
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import oracle_facts as O  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
from table_pins import K  # noqa: E402

refused, svc = r13.refused, r13.svc
STORES = {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}
SEO_NEW = "ghcr.io/darksiedceo/zbm-gate5-seo@sha256:" + "5" * 64


def vol(b, owner):
    return next(v for v in b["environment"]["volumes"] if v["mountedOn"]["serviceName"] == owner)


def put(service, *path_value):
    *path, value = path_value

    def change(b):
        x = svc(b, service)
        for k in path[:-1]:
            x = x[k]
        x[path[-1]] = value
    return change


def names(service, add=(), drop=()):
    return lambda b: svc(b, service).update(variableNames=sorted(set(svc(b, service)["variableNames"]) - set(drop) | set(add)))


# (how production differs, the label, the entry a decision needs)
CHANGES = {
    "image": (put("seo", "config", "source", {"image": SEO_NEW}), "seo:source", ("seo", "source", {"image": SEO_NEW})),
    "a setting": (put("legal", "config", "deploy", "drainingSeconds", 46), "legal:deploy:drainingSeconds", ("legal", "deploy:drainingSeconds", 46)),
    "a setting gone": (lambda b: svc(b, "legal")["config"]["deploy"].pop("restartPolicyType"), "legal:deploy:restartPolicyType",
                       ("legal", "deploy:restartPolicyType:removed", True)),
    "the schedule": (put("backup-trigger", "config", "deploy", "cronSchedule", "0 12 * * *"), "backup-trigger:deploy:cronSchedule",
                     ("backup-trigger", "deploy:cronSchedule", "0 12 * * *")),
    "a name more": (names("stripe-gateway", add=["NEW_NAME"]), "stripe-gateway:names-extra:NEW_NAME", ("stripe-gateway", "names-extra:NEW_NAME", "present")),
    "a name less": (names("seo", drop=["SEO_KILLED_CAPABILITIES"]), "seo:names-missing:SEO_KILLED_CAPABILITIES",
                    ("seo", "names-missing:SEO_KILLED_CAPABILITIES", "absent")),
    "a domain": (lambda b: svc(b, "orchestrator")["domains"]["customDomains"].append("x.example.com"), "orchestrator:domains", None),
    "a proxy": (put("finance", "tcpProxies", [{"domain": "p.example.com", "proxyPort": 1, "applicationPort": 2}]), "finance:tcp",
                ("finance", "tcp", [{"domain": "p.example.com", "proxyPort": 1, "applicationPort": 2}])),
    "the branch": (put("detection", "config", "source", {"repo": "DarksiedCEO/zbm-zbc", "branch": "main"}), "detection:source",
                   ("detection", "source", {"repo": "DarksiedCEO/zbm-zbc", "branch": "main"})),
    "the build": (put("legal", "config", "build", {"builder": "RAILPACK", "buildEnvironment": "V3"}), "legal:build",
                  ("legal", "build", {"builder": "RAILPACK", "buildEnvironment": "V3"})),
    "a volume": (lambda b: vol(b, "ledger").update(name="other"), "volume:ledger:name", ("volume:ledger", "name", "other")),
    "the region": (lambda b: b["environment"].update(region="us-east4"), "environment:region", ("environment", "region", "us-east4")),
}


class Base(r4.Base):
    def setUp(self):
        super().setUp()
        p = patch.object(sr, "open_blockers", lambda n: [])
        p.start()
        self.addCleanup(p.stop)

    def printed(self, *argv, run=None, plan=None):
        """(refusal or None, what the real command line printed BEFORE its typed confirmation)."""
        out, before = io.StringIO(), []
        with contextlib.redirect_stdout(out), patch.object(sr, "confirm", lambda phrase: before.append(out.getvalue())):
            got = refused(sr.main, [*argv, "--run", str(run or self.run), "--plan", str(plan or self.plan)])
        return got, before[0] if before else ""

    def at_capacity(self):
        self.history(*r10.before("capacity"), facts={**rs.WRITER_FACTS, "new-resources": r10.adopted_ids(self.baseline)})
        self.call("begin", "capacity")

    def capacity(self, export="made", change=lambda b: None):
        ev = {"measured_at": rs.captured_at(), "stores": STORES}
        if export == "made":
            export = rs.end_export(self.frozen, self.run)
        if export is not None:
            change(export)
            ev["end_state_export"] = export
        return rs.with_portal_health(ev)


class Unplanned(Base):
    def test_the_operator_sees_it_before_the_confirmation(self):
        """The real close of the merge with one service redeployed since the repoint, and the record it leaves."""
        self.history(*r10.before("merge"))
        self.call("begin", "merge")
        images = sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "production-branch-repoint")["images"]
        rows = rs.merge_evidence({n: {"source_repo": "DarksiedCEO/zbm-zbc", "source_branch": "production", "deployment_commit": "569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a",
                                      "image_sha256": images[n], "deployment_id": i, "deployment_created_at": at, "captured_at": rs.captured_at()}
                                  for n, (i, at) in rs.running(self.frozen).items()})
        new, now = str(uuid.uuid4()), dt.datetime.now(dt.timezone.utc)
        rows["services"]["detection"].update(deployment_id=new, deployment_created_at=now.isoformat(), captured_at=rs.captured_at())
        got, said = self.printed("close", "merge", "--result", "PASS", "--evidence", self.ev(rows), "--production-export", self.ev(rs.close_export(self.frozen, self.run, "merge", rows)))
        self.assertIsNone(got)
        line = "detection was redeployed since production-branch-repoint, not by this step (deployment " + new + ")"
        self.assertIn(line, said)
        run = sr.open_run(self.run, self.plan)[0]
        self.assertIn(line, run.chain[-1]["note"])
        self.assertEqual(sr.deployments_seen(run)["detection"][-1][::2], (new, "merge"))


class EndOfSittingOne(Base):
    def test_the_real_close_records_what_the_plan_leaves(self):
        self.at_capacity()
        got, said = self.printed("close", "capacity", "--result", "PASS", "--evidence", self.ev(self.capacity()))
        self.assertIsNone(got)
        end = sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "capacity")["end_state"]
        self.assertEqual(set(end), {"services", "volumes", "env", "deployments"})
        s = end["services"]
        self.assertEqual(s["client-portal"]["source"], {"image": rs.PORTAL_IMAGE})
        self.assertEqual(s["client-portal"]["domains"], {"serviceDomains": ["portal-example.up.railway.app:8480"], "customDomains": []})
        self.assertEqual(s["backup-trigger"]["deploy"]["cronSchedule"], "0 11 * * *")
        self.assertEqual(s["ledger"]["source"], {"image": next(a["image"] for t, r, a in O.OPERATIONS["ledger-switch"] if t == "connect_service_source")})
        self.assertIn("COMPLIANCE_LEGAL_URL", s["compliance"]["variableNames"])
        self.assertNotIn("LEDGER_SERVICE_URL", s["compliance"]["variableNames"])
        self.assertEqual(s["legal"]["deploy"]["memoryBytes"], 512_000_000)
        self.assertNotIn("latestDeployment", s["legal"])
        self.assertIn("taken from the export, by its form only: the portal image " + rs.PORTAL_IMAGE + "; its domain portal-example.up.railway.app:8480 is the one its health was read from", said)

    def test_an_end_state_that_is_not_the_plans_refuses_by_name(self):
        self.at_capacity()
        for name, (change, label, _) in CHANGES.items():
            with self.subTest(name):
                self.assertEqual(refused(self.close, "capacity", self.capacity(change=change)), "END_STATE_NOT_THE_PLANS:" + rs.shown(label))
        self.assertEqual(self.close("capacity", self.capacity()), 0)

    def test_every_later_phase_counts(self):
        """Leaving out any one operation of the oracle's later phases is a difference (a value of a name is in no export)."""
        self.at_capacity()
        phases, invisible = list(O.OPERATIONS), []
        for ph in phases[phases.index("closed-configuration") + 1:]:
            for i, op in enumerate(O.OPERATIONS[ph]):
                ops = [x for k, x in enumerate(O.OPERATIONS[ph]) if k != i]
                with patch.dict(O.OPERATIONS, {ph: ops}):
                    try:
                        export = rs.end_export(self.frozen, self.run)
                    except AssertionError:
                        continue  # the portal without its image: the fixture itself says so
                got = refused(sr.verify, "capacity", self.capacity(export), self.run, self.frozen)
                if got is None:
                    invisible.append((ph, *op[:2]))
                else:
                    self.assertIn("END_STATE_NOT_THE_PLANS:", got)
        self.assertEqual(invisible, INVISIBLE)

    def test_the_two_values_no_plan_knows_only_by_their_form(self):
        self.at_capacity()
        dom = lambda **k: put("client-portal", "domains", {"serviceDomains": ["a.up.railway.app:8480"], "customDomains": [], **k})  # noqa: E731
        for change, label in ((put("client-portal", "config", "source", {"image": "ghcr.io/darksiedceo/zbm-portal:latest"}), "source"),
                              (put("client-portal", "config", "source", {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}), "source"),
                              (dom(serviceDomains=["a.up.railway.app:8080"]), "domains"), (dom(serviceDomains=["a.up.railway.app"]), "domains"),
                              (dom(serviceDomains=["a.up.railway.app:8480", "b.up.railway.app:8480"]), "domains"), (dom(serviceDomains=[]), "domains"),
                              (dom(customDomains=["portal.example.com"]), "domains")):
            self.assertEqual(refused(self.close, "capacity", self.capacity(change=change)), "END_STATE_NOT_THE_PLANS:client-portal:" + label)
        self.assertEqual(self.close("capacity", self.capacity(change=dom())), 0)

    def test_it_is_required_fresh_and_used_once(self):
        old = rs.end_export
        self.history(*r10.before("capacity"), facts={**rs.WRITER_FACTS, "new-resources": r10.adopted_ids(self.baseline)})
        early = old(self.frozen, self.run, captured=rs.captured_at(-300))
        self.call("begin", "capacity")
        self.assertEqual(refused(self.close, "capacity", self.capacity(None)), "CAPACITY_END_STATE_EXPORT_REQUIRED")
        self.assertEqual(refused(self.close, "capacity", self.capacity(early)), "END_STATE_NOT_FRESH")
        self.assertEqual(refused(self.close, "capacity", self.capacity({})), "BASELINE_SCHEMA")
        good = rs.end_export(self.frozen, self.run)
        with patch.object(sr, "evidence_claims", lambda ks: {sr.evidence_identity(good): {"run_id": "x", "step": "y"}}):
            self.assertEqual(refused(self.close, "capacity", self.capacity(copy.deepcopy(good))), "EVIDENCE_ALREADY_USED")

    def test_an_admission_run_takes_none(self):
        run = type("R", (), {"m": {"kind": "admission"}, "chain": []})()
        self.assertEqual(refused(sr.verify, "capacity", {"measured_at": rs.captured_at(), "stores": STORES, "end_state_export": {}},
                                 self.run, self.frozen, ctx=run), "CAPACITY_SCHEMA")


# What leaving out leaves no trace in an export: a variable set to another VALUE (its name was there before).
INVISIBLE = [("compliance-commission", "set_variables", "compliance"), ("owner-activation", "set_variables", "ledger"),
             ("owner-activation", "set_variables", "legal"), ("owner-activation", "set_variables", "compliance"),
             ("owner-activation", "set_variables", "finance"), ("owner-activation", "set_variables", "seo"),
             ("control-activation", "set_variables", "coordinator"), ("control-activation", "set_variables", "observer"),
             ("schedule-activation", "set_variables", "backup-trigger")]


class Admission(Base):
    """A complete sitting 1 that really closed capacity; then freeze_plan's own command line and an admission run."""

    def setUp(self):
        super().setUp()
        self.at_capacity()
        self.end = rs.end_export(self.frozen, self.run)
        self.close("capacity", self.capacity(copy.deepcopy(self.end)))
        self.rows = [{"id": "D01-a", "status": "RESOLVED", "blocks": [], "resolution": "yes"}]
        for p in (patch.object(sr, "decisions", lambda: self.rows), patch.object(fp, "_sibling", lambda name: sr),
                  patch.object(sr, "decisions_pinned", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)
        self.n = 0

    def decide(self, *changes, status="RESOLVED", more=()):
        self.rows = [{"id": "D16-seo", "status": status, "blocks": ["admission"], "resolution": "yes",
                      "admission_changes": [dict(zip(("service", "field", "value"), c)) for c in changes]}, *more]
        fp.check_decisions({"decisions": self.rows})

    def production(self, *changes):
        b = copy.deepcopy(self.end)
        b["captured_at"] = rs.captured_at()
        for c in changes:
            c(b)
        return b

    def freeze(self, b, *more):
        """The command: (refusal or None, what it printed)."""
        self.n += 1
        private = self.root / "h/.codex/private"
        private.mkdir(parents=True, exist_ok=True)
        self.adm_plan = private / ("adm-%d.json" % self.n)
        base = self.root / ("adm-base-%d.json" % self.n)
        base.write_text(json.dumps(b))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(Path, "home", lambda: self.root / "h"):
            self.refusal = None
            try:
                fp.main([str(base), str(self.adm_plan), "--kind", "admission", *(more or ("--sitting1", str(self.run)))])
            except fp.Refused as e:
                self.refusal = e
        return self.refusal and str(self.refusal), out.getvalue()

    def begun(self):
        d = self.root / ("adm-run-%d" % self.n)
        d.mkdir(mode=0o700)
        self.assertEqual(self.call("init", "--sitting1", str(self.run), run=d, plan=self.adm_plan), 0)
        self.call("begin", "baseline", run=d, plan=self.adm_plan)
        return d

    def close_baseline(self, d, b):
        return self.printed("close", "baseline", "--result", "PASS", "--evidence", self.ev(b), run=d, plan=self.adm_plan)

    def test_the_same_production_passes(self):
        got, said = self.freeze(self.production())
        self.assertEqual((got, json.loads(said)["since_sitting1"]), (None, []))
        d = self.begun()
        got, said = self.close_baseline(d, self.production())
        self.assertIsNone(got)
        self.assertIn("against the end state sitting 1 recorded: equal in every compared field", said)

    def test_a_change_before_the_freeze_is_not_the_new_normal(self):
        """rt-nemesis walk.py drift: the admission plan was frozen from the changed production and compared with itself."""
        for name, (change, label, _) in CHANGES.items():
            with self.subTest(name):
                got, _ = self.freeze(self.production(change))
                self.assertTrue(got.startswith("ADMISSION_UNNAMED_CHANGE:1:" + rs.shown(label)), got)
                self.assertFalse(self.adm_plan.exists())

    def test_the_refusal_says_what_to_record_and_recording_it_passes(self):
        for name, (change, _, entry) in CHANGES.items():
            with self.subTest(name):
                self.rows = [{"id": "D01-a", "status": "RESOLVED", "blocks": []}]
                self.freeze(self.production(change))
                told = [x["changed_since_sitting1_without_a_decision"] for x in self.refusal.more]
                self.assertEqual(len(told), 1)
                if entry is not None:
                    self.assertEqual(told, [dict(zip(("service", "field", "value"), entry))])
                self.decide(tuple(told[0][k] for k in ("service", "field", "value")))
                got, said = self.freeze(self.production(change))
                self.assertIsNone(got)
                self.assertIn("changed since sitting 1, approved by D16-seo", said)

    def test_only_exactly_that_change_and_only_when_resolved(self):
        seo = put("seo", "config", "source", {"image": SEO_NEW})
        good = ("seo", "source", {"image": SEO_NEW})
        self.decide(good)
        self.assertIsNone(self.freeze(self.production(seo))[0])
        for entry in (("seo", "source", {"image": SEO_NEW[:-1] + "6"}), ("legal", "source", {"image": SEO_NEW}), ("seo", "build", {"image": SEO_NEW})):
            self.decide(entry)
            self.assertEqual(self.freeze(self.production(seo))[0], "ADMISSION_UNNAMED_CHANGE:1:seo:source", entry)
        for status in ("OPEN", "RECOMMENDED", "DEFERRED", "FOUNDER_CONFIRMATION_REQUIRED"):
            if status in K.freeze_plan.DECISION_STATUSES:
                self.decide(good, status=status)
                self.assertEqual(self.freeze(self.production(seo))[0], "ADMISSION_UNNAMED_CHANGE:1:seo:source", status)
        self.decide(good)
        both = self.production(seo, names("legal", add=["X_Y"]))
        self.assertEqual(self.freeze(both)[0], "ADMISSION_UNNAMED_CHANGE:1:legal:names-extra:\"X_Y\":NOT_OUR_WORDS")
        self.decide(("legal", "deploy:drainingSeconds", 46))
        for v in (46.0, "46", True, 47):  # exactly the value
            self.assertIsNotNone(self.freeze(self.production(put("legal", "config", "deploy", "drainingSeconds", v)))[0])

    def test_a_value_the_export_does_not_report_cannot_be_approved(self):
        end = copy.deepcopy(sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "capacity")["end_state"])
        now = sr.comparable(fp.check_baseline(self.production(lambda b: vol(b, "ledger").update(name=None)), "admission"))
        self.decide(("volume:ledger", "name-reported", "null"))
        with self.assertRaises(sr.Refused) as c:
            sr.changes_since(now, end)
        self.assertEqual(str(c.exception), "ADMISSION_UNNAMED_CHANGE:1:volume:ledger:name-reported")
        self.assertIn("take a new export", c.exception.more[0]["how"])

    def test_a_change_after_the_freeze_and_what_is_shown(self):
        seo = put("seo", "config", "source", {"image": SEO_NEW})
        self.decide(("seo", "source", {"image": SEO_NEW}), ("legal", "names-extra:NOT_THERE", "present"))
        self.assertIsNone(self.freeze(self.production(seo))[0])
        d = self.begun()
        for change in (lambda b: None, names("legal", add=["X_Y"])):
            self.assertIsNotNone(self.close_baseline(d, self.production(*(() if change is None else (change,))))[0])
        new = str(uuid.uuid4())
        got, said = self.close_baseline(d, self.production(seo, lambda b: put("seo", "latestDeployment", {"id": new, "at": b["captured_at"], "status": "SUCCESS"})(b)))
        self.assertIsNone(got)
        self.assertIn("pass_will_record", said)
        for text in ("changed since sitting 1, approved by D16-seo: seo source = ", SEO_NEW, "approved by D16-seo but not found in production: legal names-extra:NOT_THERE",
                     "deployment since sitting 1: seo " + new + " SUCCESS, was ", "redeployed since the freeze: seo"):
            self.assertIn(text, said.replace("\\\"", "\""))

    def test_a_deployment_that_is_gone_or_older_than_sitting_1_left(self):
        """Round 20: a rollback is no change a decision could name."""
        left = svc(self.end, "seo")["latestDeployment"]
        older = {"id": str(uuid.uuid4()), "at": "2026-12-01T00:00:00Z", "status": "SUCCESS"}
        now = lambda d: self.freeze(self.production(put("seo", "latestDeployment", d)))[0]  # noqa: E731
        self.assertEqual(now(None), "DEPLOYMENT_GONE:seo")
        self.assertEqual(now(older), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:seo")
        self.assertEqual(now({**older, "at": left["at"]}), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:seo")  # another id of the same instant
        self.assertIsNone(now(left))

    def test_the_baseline_itself_compares_with_sitting_1(self):
        """Even if the plan's own frozen baseline had the change (a plan that never went through the freeze's check)."""
        b = self.production(put("seo", "config", "source", {"image": SEO_NEW}))
        with patch.object(fp, "since_sitting1", lambda raw, frozen: []):
            self.assertIsNone(self.freeze(b)[0])
        d = self.begun()
        self.assertEqual(self.close_baseline(d, dict(b, captured_at=rs.captured_at()))[0], "ADMISSION_UNNAMED_CHANGE:1:seo:source")

    def test_the_plan_names_its_sitting_1(self):
        self.assertEqual(self.freeze(self.production(), "--kind", "admission")[0], "SITTING1_REQUIRED")
        self.freeze(self.production())
        plan = json.loads(self.adm_plan.read_text())
        s1 = plan["sitting1"]
        run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
        self.assertEqual((s1["binding"]["run_dir"], s1["binding"]["run_id"]), (str(self.run.resolve()), run_id))
        self.assertEqual("%d:%s:PASS" % (s1["binding"]["head_seq"], s1["binding"]["head_sha256"]), self.ks.get_head(run_id))
        other = copy.deepcopy(plan)
        other["sitting1"]["end_state"]["services"]["seo"]["source"] = {"image": SEO_NEW}
        head = copy.deepcopy(plan)
        head["sitting1"]["binding"]["head_sha256"] = "0" * 64
        for i, bad in enumerate((other, head)):
            self.adm_plan.write_text(json.dumps(bad))
            d = self.root / ("bad-%d" % i)
            d.mkdir(mode=0o700)
            self.assertEqual(refused(self.call, "init", "--sitting1", str(self.run), run=d, plan=self.adm_plan), "SITTING1_NOT_THE_PLANS")
        for bad in ({k: v for k, v in plan.items() if k != "sitting1"}, {**plan, "sitting1": {}}, {**plan, "sitting1": {**s1, "end_state": {}}}):
            self.adm_plan.write_text(json.dumps(bad))
            self.assertEqual(refused(sr.load_plan, self.adm_plan), "FROZEN_PLAN")
        self.assertEqual(refused(fp.main, [str(self.plan), "x"]) and refused(fp.freeze, json.dumps(self.production()), kind="admission"), "SITTING1_REQUIRED")

    def test_a_sitting_1_without_a_recorded_end_state(self):
        with patch.object(sr, "chain_facts", lambda chain, n, real=sr.chain_facts: None if n == "capacity" else real(chain, n)):
            self.assertEqual(self.freeze(self.production())[0], "SITTING1_END_STATE_NOT_RECORDED")


class DecisionEntries(unittest.TestCase):
    def test_the_grammar(self):
        row = {"id": "D16-seo", "status": "RESOLVED", "blocks": []}
        good = {"service": "seo", "field": "source", "value": {"image": SEO_NEW}}
        check = lambda *cs, **k: refused(fp.check_decisions, {"decisions": [{**row, "admission_changes": list(cs), **k}]})  # noqa: E731
        self.assertIsNone(check(good, {**good, "service": "volume:ledger", "field": "name-reported", "value": "x"}, {**good, "service": "environment", "field": "region"}))
        bad = "DECISIONS_ADMISSION_CHANGES:\"D16-seo\":NOT_OUR_WORDS"
        for c in ({**good, "value": None}, {**good, "service": "nobody"}, {**good, "service": "volume:seo-x"}, {**good, "service": ["seo"]}, {**good, "field": ""},
                  {**good, "field": "a b"}, {**good, "field": "*"}, {**good, "field": 5}, {**good, "x": 1}, {k: v for k, v in good.items() if k != "field"}, "seo",
                  {**good, "value": "x" * 4001}, {**good, "value": "a\u202eb"}, {**good, "value": "Bearer abcdef12"}, {**good, "value": {"a": ["sk_live_" + "Q" * 20]}}):
            self.assertEqual(check(c), bad, c)
        self.assertEqual(refused(fp.check_decisions, {"decisions": [{**row, "admission_changes": []}]}), bad)
        self.assertEqual(refused(fp.check_decisions, {"decisions": [{**row, "admission_changes": good}]}), bad)
        self.assertEqual(check(*[{**good, "field": "deploy:a%d" % i} for i in range(33)]), bad)
        self.assertEqual(check(good, {**good, "value": 1}), bad + ":NAMED_TWICE")
        two = [{**row, "admission_changes": [good]}, {**row, "id": "D17-x", "admission_changes": [good]}]
        self.assertEqual(refused(fp.check_decisions, {"decisions": two}), "DECISIONS_ADMISSION_CHANGES:\"D17-x\":NOT_OUR_WORDS:NAMED_TWICE")

    def test_andre_sees_it_and_his_fingerprint_covers_it(self):
        row = {"id": "D16-seo", "status": "RESOLVED", "blocks": [], "resolution": "yes",
               "admission_changes": [{"service": "seo", "field": "source", "value": {"image": SEO_NEW}}]}
        text = sr.decision_text_block(row)
        lines = text.split("\n")
        self.assertIn("admission_changes:", lines)
        self.assertIn(SEO_NEW, "".join(x[4:] for x in lines if x.startswith("  | ")))
        self.assertTrue(all(len(x) <= 100 for x in lines))
        other = copy.deepcopy(row)
        other["admission_changes"][0]["value"]["image"] = SEO_NEW[:-1] + "6"
        self.assertNotEqual(sr.decision_fp(row), sr.decision_fp(other))

    def test_the_decisions_file_as_it_is_has_none(self):
        """No exception is approved: D16 still needs its own decision (coordinator, 2026-12-23)."""
        text = (TESTS.parents[1] / "deploy/gate5/open_decisions.json").read_text()
        self.assertEqual(sr.approved_changes(), {})
        self.assertNotIn("admission_changes", text)


if __name__ == "__main__":
    unittest.main()
