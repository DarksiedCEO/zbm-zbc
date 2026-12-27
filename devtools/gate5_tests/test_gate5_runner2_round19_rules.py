"""Round 19, classes E and G (brief gate5-runner2-round19.md): the rehearsal supplies no answer, the reviewed head is the code that
runs, both forms of a merge, partial clones, list order, one instant for the first due, the evidence registry's anchor, the JSON
limit and credential spellings. Synthetic data only."""
import ast
import copy
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
GATE5 = REPO / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18  # noqa: E402
from table_pins import K  # noqa: E402

refused, svc = r13.refused, r13.svc
U = dt.timezone.utc


class Git(unittest.TestCase):
    """A small repository with the real gate5 files in the lane."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.base, self.reviewed, self.squash, _ = rs.git_repo(Path(self.tmp.name) / "repo")
        for p in (patch.object(sr, "GIT_REPO", self.repo), patch.object(sr, "MERGE_BASE_COMMIT", self.base),
                  patch.object(sr, "MAIN_REF", "refs/heads/probe")):
            p.start()
            self.addCleanup(p.stop)
        self.main_is(self.base)

    def git(self, *a, data=None):
        return subprocess.run(["git", "-C", str(self.repo), *a], input=data, capture_output=True, check=True, env={
            "PATH": os.environ["PATH"], "HOME": self.tmp.name, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}).stdout.decode().strip()

    def main_is(self, commit):
        self.git("update-ref", "refs/heads/probe", commit)

    def with_file(self, commit, path, text):
        """A commit's tree with one file set (None: removed)."""
        idx = {"GIT_INDEX_FILE": str(Path(self.tmp.name) / "idx")}
        with patch.dict(os.environ, idx):
            env = lambda *a, data=None: subprocess.run(["git", "-C", str(self.repo), *a], input=data, capture_output=True, check=True,  # noqa: E731
                                                       env={"PATH": os.environ["PATH"], "HOME": self.tmp.name, **idx}).stdout.decode().strip()
            env("read-tree", commit)
            if text is None:
                env("update-index", "--force-remove", path)
            else:
                env("update-index", "--add", "--cacheinfo", "100644," + self.git("hash-object", "-w", "--stdin", data=text) + "," + path)
            return env("write-tree")

    def test_the_reviewed_head_is_the_code_that_runs(self):
        """rt-nemesis stale_head: an older lane commit as --reviewed-head, one file at a time, for every pinned file."""
        self.assertIsNone(refused(sr.PlannedMerge, self.reviewed))
        n = 0
        for f in K.freeze_plan.INPUTS:
            for text in (b"older\n", None):
                stale = self.git("commit-tree", self.with_file(self.reviewed, "deploy/gate5/" + f, text), "-p", self.base, "-m", "older")
                self.assertEqual(refused(sr.PlannedMerge, stale), "REVIEWED_HEAD_HAS_OTHER_CODE:" + f)
                n += 1
        self.assertGreater(n, 50)
        with rs.before_the_merge(), patch.object(sr, "head_holds_this_code", side_effect=sr.Refused("REVIEWED_HEAD_HAS_OTHER_CODE:x")):
            for p in rs.merge_patches():
                p.start()
                self.addCleanup(p.stop)
            frozen = r18.frozen_with()
            self.assertEqual(refused(sr.rehearse_at_freeze, frozen), "NOT_READY:merge:REVIEWED_HEAD_HAS_OTHER_CODE:x")

    def test_both_forms_of_a_merge_have_the_reviewed_tree(self):
        """rt-labyrinth r_merge: a file added while merging."""
        tree, extra = self.git("rev-parse", self.reviewed + "^{tree}"), self.with_file(self.reviewed, "extra", b"unreviewed\n")
        for parents in ((self.base,), (self.base, self.reviewed)):
            ps = [x for p in parents for x in ("-p", p)]
            good, bad = (self.git("commit-tree", t, *ps, "-m", "m") for t in (tree, extra))
            self.main_is(good)
            self.assertIsNone(refused(sr.merge_commit_check, good, self.reviewed))
            self.main_is(bad)
            self.assertEqual(refused(sr.merge_commit_check, bad, self.reviewed), "MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD")

    def test_main_moved_after_the_repoint(self):
        """Somebody pushed to main between the repoint and the merge. The squash then has a tree nobody reviewed and refuses. The way
        forward: take the push back on main, then squash (also when the lane was squashed on top of it already)."""
        def commit(tree, parent):
            return self.git("commit-tree", tree, "-p", parent, "-m", "m")

        def merged(main):
            self.main_is(main)
            return refused(sr.merge_commit_check, main, self.reviewed, self.base)
        base, lane = (self.git("rev-parse", c + "^{tree}") for c in (self.base, self.reviewed))
        pushed = commit(self.with_file(self.base, "other", b"pushed\n"), self.base)
        on_top = commit(self.with_file(self.reviewed, "other", b"pushed\n"), pushed)
        self.assertEqual(merged(on_top), "MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD")
        self.assertIsNone(merged(commit(lane, commit(base, pushed))))  # taken back before the squash
        self.assertIsNone(merged(commit(lane, commit(base, on_top))))  # both taken back, then the squash again

    def test_a_partial_clone_is_no_answer(self):
        """rt-siphon lazygit: git would fetch what is missing. Each key that marks one refuses; and no git call may fetch."""
        for key, value in (("extensions.partialClone", "origin"), ("remote.origin.promisor", "true"),
                           ("remote.origin.partialclonefilter", "blob:none"), ("remote.up.stream.promisor", "true")):
            self.git("config", key, value)
            self.assertEqual(refused(sr.git_answers, self.reviewed), "MERGE_COMMIT_UNVERIFIABLE", key)
            self.git("config", "--unset", key)
        self.assertIsNone(refused(sr.git_answers, self.reviewed))
        envs, real = [], subprocess.run
        with patch.object(sr.subprocess, "run", lambda a, **k: envs.append(k["env"]) or real(a, **k)):
            sr.git_answers(self.reviewed)
        self.assertEqual({e.get("GIT_NO_LAZY_FETCH") for e in envs}, {"1"})


class NoAnswerIsSupplied(unittest.TestCase):
    """rt-counterfeit rehearsal_hardcoded: a plan that does not do it is not ready."""

    def setUp(self):
        for p in rs.merge_patches():
            p.start()
            self.addCleanup(p.stop)

    def ready(self, change):
        with rs.before_the_merge():
            return refused(sr.rehearse, r18.plan_with(change), git=sr.PlannedMerge(rs.reviewed_head()))

    def test_a_plan_that_does_not_do_it(self):
        def value(phase, role, key, new):
            def f(frozen):
                sid = frozen["target"]["services"][role]
                o = next(o for o in r18.ops(frozen, phase) if o["tool"] == "set_variables" and o["arguments"]["serviceId"] == sid)
                o["arguments"]["variables"].pop(key) if new is None else o["arguments"]["variables"].update({key: new})
            return f

        def without(role):
            def f(frozen):
                sid, p = frozen["target"]["services"][role], next(p for p in frozen["phases"] if p["name"] == "owner-activation")
                p["operations"] = [o for o in p["operations"] if o["arguments"]["serviceId"] != sid]
            return f
        for change, want in (
                (value("schedule-activation", "backup-trigger", "BACKUP_LAUNCH_ENABLED", "0"), "schedule-activation:SCHEDULE_READBACK"),
                (value("schedule-activation", "backup-trigger", "BACKUP_LAUNCH_ENABLED", None), "schedule-activation:SCHEDULE_READBACK"),
                (value("closed-configuration", "seo", "SEO_KILLED_CAPABILITIES", "audit,fetch"), "closed-configuration:CONVERGE_VALUE:seo:SEO_KILLED_CAPABILITIES"),
                (value("compliance-commission", "compliance", "LEDGER_SERVICE_URL", "http://x:1"), "compliance-commission:COMMISSION_LEDGER_URL_NOT_STAGED"),
                (value("compliance-commission", "compliance", "LEDGER_SERVICE_URL", None), "compliance-commission:COMMISSION_LEDGER_URL_NOT_STAGED"),
                *((without(o), "owner-activation:%s:STAGED_SERVICES_NOT_FROZEN_PHASE" % o) for o in K.sitting_runner.OWNER_ORDER)):
            self.assertEqual(self.ready(change), "NOT_READY:" + want)

    def test_no_constant_of_a_check_in_the_evidence_builder(self):
        """The names (constants and functions) and the strings a check compares with, that the builder uses too: each is on
        the list with its reason. A new one fails here."""
        tree = ast.parse((GATE5 / "sitting_runner.py").read_text())
        rehearsal = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Rehearsal")
        builders = [m for m in rehearsal.body if isinstance(m, ast.FunctionDef) and m.name in (
            "export", "deployed", "guard", "staged", "attest", "begin_evidence", "planned", "close_evidence", "closing", "staged_step", "binding", "names")]
        self.assertEqual(len(builders), 12)
        walk = r18.Codes(tree)
        checks = [walk.functions[f] for f in walk.reached()]
        module = {t.id for n in tree.body if isinstance(n, ast.Assign) for x in n.targets for t in ast.walk(x) if isinstance(t, ast.Name)} | set(walk.functions)

        def used(nodes, compared_only):
            names, texts = set(), set()
            for f in nodes:
                keys = {id(k) for n in ast.walk(f) if isinstance(n, ast.Dict) for k in n.keys} | {
                    id(n.slice) for n in ast.walk(f) if isinstance(n, ast.Subscript)} | {id(f.body[0].value) if isinstance(f.body[0], ast.Expr) else 0}
                for n in ast.walk(f):
                    if compared_only and not isinstance(n, ast.Compare):
                        continue
                    for x in ast.walk(n) if compared_only else [n]:
                        if isinstance(x, ast.Name) and x.id in module:
                            names.add(x.id)
                        elif isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id in ("pt", "provision_operator", "capacity_report"):
                            names.add(x.value.id + "." + x.attr)
                        elif isinstance(x, ast.Constant) and type(x.value) is str and id(x) not in keys and x.value:
                            texts.add(x.value)
            return names, texts
        built, compared = used(builders, False), used(checks, True)
        self.assertEqual(built[0] & compared[0], set(ALLOWED_NAMES))
        names = {s[0] if isinstance(s, tuple) else s["name"] for s in K.sitting_runner.STEPS} | set(K.sitting_runner.EVIDENCE_KINDS)
        self.assertGreater(len(names), 25)  # which step, which kind of evidence: no answer
        self.assertEqual((built[1] & compared[1]) - names, set(ALLOWED_TEXTS))


ALLOWED_NAMES = {
    "OWNER_ORDER": "which services have a supervisor that writes a log of an owner",
    "TRIGGER_HAS_ENDED": "how long the operator waits before the export: the rehearsal's clock goes on by it", "canonical_instant": "reads that clock", "instant": "reads that clock",
    "BY_NAME": "a step's row", "COMMITTED_STEPS": "the steps whose file also holds the operator's clock",
    "PRODUCTION_COMMIT_FULL": "what the four services run: Railway shows it, no plan operation makes it (the branch is pinned to it)",
    "SEED_SHA256": "the commissioning program's output",
    "COMMISSION_ONE_SHOT": "the operator stages it by hand (compliance_README): it is in no plan operation",
    "CRASH_TARGET": "the operator's choice of the service to crash (D09)",
    "ROUTING_REDEPLOYED": "the services the operator redeploys by hand",
    "pt.REPO_SOURCED": "which services are read back",
    "PLANNED_MERGE": "the mark for a merge that is not made yet; the git check knows it and nothing else does",
    "PORTAL_UNKNOWN": "the two slots the plan leaves open (portal image, domain): the rehearsal fills them with stand-ins of the right form",
    "decision_fp": "Andre types the printed fingerprint", "CUSTODY_STEP": "a step's name",
    "sha": "makes stand-in digests", "first_due_for": "the operator's calculation, as printed (D12)",
    "canonical": "writes JSON"}
ALLOWED_TEXTS = {
    "set_variables": "the plan's tool name: finds its operations", "cronSchedule": "the name of a field", ":": "joins a name", ".": "joins a name",
    **dict.fromkeys(("CLOSED", "OPEN", "ARMED", "ACCEPTED"), "the words of the images' own log (supervisor_log.py); test_gate5_runner2_round30_real judges the lines of the real programs"), "PASS": "the operator's statement", "CRASHED": "the crash the operator makes",
    "COMMISSIONED_CLOSED": "the commissioning program's output", "image": "the form of a source", "ledger": "a service's name",
    "compliance": "a service's name", "config.load": "where the operator reads that the log of Compliance ends (round 28)",
    "UNKNOWN": "the status of a begin record: finds what the operator gave at the begin"}


class ListOrder(unittest.TestCase):
    """rt-gremlin list_order: an order Railway does not promise is no difference; where order has meaning it is one."""

    def setUp(self):
        for p in rs.merge_patches():
            p.start()
            self.addCleanup(p.stop)

    def plan(self, patterns):
        def shape(b):
            svc(b, "orchestrator")["domains"] = {"serviceDomains": ["b.up.railway.app:8080", "a.up.railway.app:8080"], "customDomains": ["z.example.com", "y.example.com"]}
            svc(b, "orchestrator")["tcpProxies"] = [{"domain": d, "proxyPort": 1, "applicationPort": 2} for d in ("p2.example.com", "p1.example.com")]
            svc(b, "legal")["config"]["build"]["watchPatterns"] = list(patterns)
        b, _ = rs.live_shape_export("sitting", captured=rs.captured_at(-5))
        shape(b)
        return b, fp.freeze(json.dumps(b), rs.reviewed_head())

    def test_an_order_without_meaning_is_no_difference(self):
        for patterns, meaning in ((("services/x/**", "deploy/**"), False), (("services/**", "!services/x/**"), True)):
            b, frozen = self.plan(patterns)
            want = sr.expected_after("baseline", frozen, {})
            self.assertEqual(sr.compare(fp.check_baseline(copy.deepcopy(b), "sitting"), want), [])
            identity = sr.evidence_identity(b)
            for change, label, matters in (
                    (lambda c: svc(c, "orchestrator")["domains"]["serviceDomains"].reverse(), "orchestrator:domains", False),
                    (lambda c: svc(c, "orchestrator")["domains"]["customDomains"].reverse(), "orchestrator:domains", False),
                    (lambda c: svc(c, "orchestrator")["tcpProxies"].reverse(), "orchestrator:tcp", False),
                    (lambda c: svc(c, "legal")["config"]["build"]["watchPatterns"].reverse(), "legal:build", meaning)):
                c = copy.deepcopy(b)
                change(c)
                self.assertEqual(sr.compare(fp.check_baseline(c, "sitting"), want), [label] if matters else [])
                self.assertEqual(sr.evidence_identity(c), identity)
            c = copy.deepcopy(b)
            svc(c, "orchestrator")["domains"]["serviceDomains"].pop()
            self.assertEqual(sr.compare(fp.check_baseline(c, "sitting"), want), ["orchestrator:domains"])


class Readiness(r13.LiveBase):
    def test_no_midnight_between_the_choice_and_the_check_of_the_first_due(self):
        """rt-nemesis timeloc: 12 of 180 start times before a Los Angeles midnight were refused."""
        midnight = dt.datetime(2026, 12, 24, 8, tzinfo=U)
        with rs.before_the_merge():
            frozen, git = r18.frozen_with(), sr.PlannedMerge(rs.reviewed_head())
            for back in range(0, 45 * 60, 30):
                self.assertIsNone(refused(sr.rehearse, frozen, git=git, now=midnight - dt.timedelta(seconds=back)), back)

    def test_a_writers_state_file_that_is_there_already(self):
        self.history("baseline", "decisions")
        run = sr.open_run(self.run, self.plan)[0]
        with rs.before_the_merge():
            self.assertIsNone(refused(sr.repoint_readiness, run, self.frozen))
            for make in (lambda f: f.write_text("{}"), lambda f: f.symlink_to("nowhere")):
                make(self.run / "writer-state.json")
                self.assertEqual(refused(sr.repoint_readiness, run, self.frozen), "NOT_READY:secret-provision:WRITER_STATE_ALREADY_PRESENT")
                (self.run / "writer-state.json").unlink()


class RegistryAnchor(T.Base):
    """rt-blackout registry_wedge: a failure at the anchor is repaired by the next load, so two never add up."""
    IDS = ["%064x" % i for i in range(1, 12)]

    def markers(self):
        return sum(not f.name.startswith(".tmp-") for f in Path(sr.registry_dir()).iterdir())

    def anchored(self):
        return int((sr.KEYSTORE.get_registry(sr.registry_id()) or "0:").split(":")[0])

    def test_two_failures(self):
        sr.claim_evidence(self.IDS[0], "r", "baseline", sr.KEYSTORE)

        def fails(*a):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")
        loads = [lambda: sr.registry_check(sr.KEYSTORE, create=False), lambda: sr.registry_check(sr.KEYSTORE), lambda: sr.evidence_claims(sr.KEYSTORE),
                 lambda: sr.registry_claims(sr.KEYSTORE), lambda: None]
        for between in loads:
            before = self.markers()
            with patch.object(type(sr.KEYSTORE), "set_registry", fails):
                self.assertEqual(refused(sr.claim_evidence, self.IDS[before], "r", "merge", sr.KEYSTORE), "KEYSTORE_WRITE_FAILED")
                self.assertEqual((self.markers(), self.anchored()), (before + 1, before))
                # the key store still refuses: the next claim adds no second marker past the anchor
                self.assertEqual(refused(sr.claim_evidence, self.IDS[before + 1], "r", "routing", sr.KEYSTORE), "KEYSTORE_WRITE_FAILED")
                self.assertEqual((self.markers(), self.anchored()), (before + 1, before))
            between()
            if between() is not None:
                self.assertEqual(self.anchored(), before + 1)
            sr.claim_evidence(self.IDS[before + 1], "r", "routing", sr.KEYSTORE)
            self.assertEqual((self.markers(), self.anchored()), (before + 2, before + 2))

    def test_the_first_claim(self):
        with patch.object(type(sr.KEYSTORE), "set_registry", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            self.assertEqual(refused(sr.claim_evidence, self.IDS[0], "r", "baseline", sr.KEYSTORE), "KEYSTORE_WRITE_FAILED")
        self.assertEqual((self.markers(), self.anchored()), (1, 0))
        sr.registry_check(sr.KEYSTORE)
        self.assertEqual(self.anchored(), 1)


class CredentialText(unittest.TestCase):
    F = "zq7" + "Fake9"

    def test_each_spelling(self):
        f = self.F
        bad = ("mysql -u root -p" + f, "x -pHunter", "x -p'" + f + "'", "curl -u admin:" + f, "curl --user admin:" + f, "curl --user=admin:x", "curl -uadmin:" + f,
               "run ghp_" + f * 4, "gho_" + f * 4, "github_pat_" + f * 4, "AKIA" + "IOSFODNN7EXAMPLE", "id ASIA" + "IOSFODNN7EXAMPLE", "x -p " + f)
        good = ("mkdir -p /data", "docker run -p 8080:80 x", "x -p8080:80", "x -p/data", "find . -path x -print", "node -prof x", "cp -pr a b", "run -u 1000:1000 x",
                "run --user 0:0", "sort -u file", "python -u main.py", "curl -u admin x", "MALAKIA12345678901234567", "ghp_short")
        for s in bad:
            self.assertTrue(sr.secretish(s), s)
        for s in good:
            self.assertFalse(sr.secretish(s), s)

    def test_the_start_commands_production_has_still_pass(self):
        facts, _ = rs.live_shape_export("sitting", captured=rs.captured_at(-5))
        texts = [v for s in facts["services"] for v in s["config"]["deploy"].values() if type(v) is str]
        texts += list(K.sitting_runner.COMMISSION_ONE_SHOT.splitlines()) + list(fp.plan_expect()["start_command"].values())
        self.assertGreater(len(texts), 10)
        self.assertEqual([t for t in texts if sr.secretish(t)], [])


if __name__ == "__main__":
    unittest.main()
