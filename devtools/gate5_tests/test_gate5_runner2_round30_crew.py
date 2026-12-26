"""Round 30, the cleaning crew: what red team 29 brought and what had only been logged. One class per place of the program. Synthetic data only."""
import copy
import datetime as dt
import errno
import io
import json
import os
import re
import signal
import sys
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_ids as ids  # noqa: E402
import test_gate5_runner2_round27_rules as rules  # noqa: E402
import test_gate5_runner2_round29_late as late  # noqa: E402
import test_gate5_runner2_round29_signals as signals  # noqa: E402

ONCE = ("secret-provision", "compliance-commission")
FILES = ("closed-configuration", "secret-provision", "secret-commit", "compliance-commission")


def without_tests(cls):
    """The fixtures of a class of another module, not its tests."""
    return {n: None for n in dir(cls) if n.startswith("test")}


class AFinding(late.AFinding):
    locals().update(without_tests(late.AFinding))

    def found(self, step):
        """A deployment by hand that nobody rules out at the begin of the step. Returns (files read before it, files read after it, the refusal)."""
        self.up_to(step)
        older = self.files(step)
        self.production.deploy("ledger")
        newer = self.files(step)
        no = self.says_no(lambda: self.begin(step, newer))
        self.assertTrue(no.startswith("HAND_DEPLOYMENT"), no)
        return older, newer, self.told

    def test_older_files_begin_nothing(self):
        for step in FILES:
            with self.subTest(step):
                rs.restart(self)
                older, newer, _ = self.found(step)
                for files in (older, newer):
                    no = self.begin(step, files)
                    self.assertRegex(no, "^(FILE_OLDER_THAN_A_FINDING|GUARD_OLDER_THAN_A_DOUBT):")
                self.assertNotIn(step, sr.chain_state(self.chain()))
                self.assertIsNone(self.begin(step, self.files(step)))  # read after the finding: asked again, and it goes on

    def test_what_not_begun_means_is_said_at_a_step_that_starts_once(self):
        for step in FILES:
            with self.subTest(step):
                rs.restart(self)
                said = [x["the_step_was"] for x in self.found(step)[2] if "the_step_was" in x]
                self.assertEqual(len(said), step in ONCE)
                for x in said:
                    self.assertIn("only that the runner had not begun it", x)

    def test_status_names_it_first_and_orders_nothing_else(self):
        self.found("closed-configuration")
        held = sr.status(self.run)["held_by"]
        self.assertEqual(held["step"], "closed-configuration")
        self.assertIn("give the same begin again, with files that you read after this finding", held["how"])
        rs.restart(self)
        step = "ledger-switch"
        self.up_to(step)
        self.assertNotIn("held_by", sr.status(self.run))
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        self.assertTrue(self.says_no(lambda: self.close(step, ev)).startswith("HAND_DEPLOYMENT"))
        now = sr.status(self.run)
        self.assertIn("close this step again", now["held_by"]["how"])
        self.assertEqual(now["open_step"]["actions"], [])
        self.assertIn("close this step again", now["open_step"]["next"])

    def test_no_answer_of_the_key_store_counts_as_reserved(self):
        step = "secret-provision"
        self.up_to(step)
        run = sr.open_run(self.run, self.plan)[0]
        self.assertFalse(sr.reserved_here(run, step))

        def silent(*_a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(self.ks, "get_onetime", silent):
            self.assertTrue(sr.reserved_here(run, step))

    def test_a_finding_with_another_word_is_not_ours(self):
        """Signed with the key of the run, and yet no word that the runner writes: it is shown as not proven."""
        self.found("secret-provision")
        run = sr.open_run(self.run, self.plan)[0]
        f, r = self.finding()
        for word, ours in (("not begun", True), ("begun", True), ("perhaps", False), (None, False)):
            r = {k: v for k, v in r.items() if k != "hmac"} | {"the_step_was": word}
            f.write_bytes(sr.canonical({**r, "hmac": sr.mac(run.key, r)}))
            self.assertEqual(sr.read_doubt(run, f.name)[0] is not None, ours, word)

    def test_the_file_of_the_finding_is_named_by_its_digest(self):
        step = "closed-configuration"
        self.found(step)
        self.assertNotEqual(self.finding()[1]["file_sha256"], "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        self.assertRegex(self.finding()[1]["file_sha256"], "^[0-9a-f]{64}$")


class WhileStaged(unittest.TestCase):
    def said(self, step, code):
        return [x for x in getattr(sr.while_staged(step, sr.Refused(code)), "more", ()) if "before_anything_else" in x]

    def test_only_until_the_step_is_begun(self):
        for step in ("compliance-commission", "secret-commit"):
            self.assertEqual(len(self.said(step, "SERVICE_NOT_RUNNING:ledger:CRASHED")), 1)
            for code in ("STEP_ALREADY_BEGUN_NO_RETRY", "STEP_IS_BEGUN_THEN_KEYSTORE_READ_FAILED"):
                self.assertEqual(self.said(step, code), [])
        for step in ("baseline", "closed-configuration", "secret-provision", "ledger-switch", "routing", "capacity"):
            self.assertEqual(self.said(step, "SERVICE_NOT_RUNNING:ledger:CRASHED"), [], step)

    def test_what_the_writer_staged_is_never_discarded(self):
        text = self.said("secret-commit", "X")[0]["before_anything_else"]
        self.assertIn("Press no Deploy, and discard nothing", text)

        def judge(name):
            raise sr.Refused("SERVICE_NOT_RUNNING:" + name + ":CRASHED")
        with self.assertRaises(sr.Refused) as no:
            sr.for_each(["compliance"], judge)
        orders = [v for x in sr.while_staged("secret-commit", no.exception).more for k, v in x.items() if k in ("how", "next", "deploy_once_more", "wait_for", "first") and "deploy" in str(v).casefold()]
        self.assertTrue(orders)
        for x in orders:
            self.assertTrue(x.startswith("by Redeploy on its row, as the first line says: "), x)

    def test_a_deploy_that_was_pressed_too_early_is_looked_for_first(self):
        for code in ("COMMISSION_LEDGER_URL_NOT_STAGED", "COMMISSION_START_COMMAND_NOT_STAGED"):
            text = cp.how_of(code)
            self.assertLess(text.index("a Deploy was pressed too early"), text.index("stage both"))
        self.assertNotIn("too early", cp.how_of("CONVERGE_STAGED_MISSING"))


class TheWayBack(late.seven.Base):
    def test_the_rollback_of_routing_is_deployed(self):
        text = sr.BY_NAME["routing"]["rollback"]
        self.assertLess(text.index("put the recorded URL names back"), text.index("then press Deploy for that"))
        self.assertNotIn("redeploy affected", text)

    def test_after_the_owners_own_stop(self):
        """`stop`, a STOP file and a FAIL, at a step that has only the whole way back and between two steps: the answer of `stop` and every later status show it."""
        for how in ("command", "file", "fail", "between"):
            with self.subTest(how):
                rs.restart(self)
                self.up_to("routing")
                if how == "between":
                    want = "ledger-switch"
                else:
                    want = "routing"
                    self.assertIsNone(self.begin("routing", self.files("routing")))
                if how == "file":
                    (self.run / "STOP").write_text("STOP\n")
                elif how == "fail":
                    self.close("routing", None, "FAIL")
                else:
                    out = io.StringIO()
                    with redirect_stdout(out):
                        sr._reset_snapshot()
                        sr.main(["stop", "--run", str(self.run)])
                    self.assertIn("if_you_have_to_go_back", out.getvalue())
                back = sr.status(self.run)["if_you_have_to_go_back"]
                self.assertEqual((back["step"], "the_whole_way_back" in back), (want, want == "routing"))
                self.assertIn("press Deploy", back["rollback"])

    def test_not_where_nothing_was_changed(self):
        for names, there in ((["baseline"], False), (["baseline", "decisions"], False), (["baseline", "decisions", "production-branch-repoint"], True), (["baseline", "capacity"], True)):
            chain = [{"step": n, "status": "PASS"} for n in names]
            self.assertEqual(bool(sr.gone_back(chain, "sitting")), there, names)
            self.assertEqual(sr.gone_back(chain, "admission"), {})


class TheHead(signals.AtEveryWait):
    locals().update(without_tests(signals.AtEveryWait))

    def begun_with(self, step, reads, write=None):
        """Ctrl-C while the head of the begin is written; then so many looks without an answer, and what the write back does."""
        self.ready(step)
        self.go, back, left = 0, [], [reads]
        real_set, real_get = self.ks.set_head, self.ks.get_head

        def set_head(run_id, value):
            if back and write is not None and not value.endswith((":STOP", ":FAIL")):
                return write(real_set, run_id, value)
            real_set(run_id, value)
            if value.endswith(":UNKNOWN"):
                back.append(value)
                os.kill(os.getpid(), signal.SIGINT)

        def get_head(run_id):
            if back and left[0]:
                left[0] -= 1
                raise sr.Refused("KEYSTORE_READ_FAILED")
            return real_get(run_id)
        with patch.object(self.ks, "set_head", set_head), patch.object(self.ks, "get_head", get_head), patch.object(sr, "retry_wait", lambda s: True):
            return self.begin(step)

    def test_a_look_without_an_answer_is_repeated(self):
        for step in self.ONE_TIME:
            for reads in (1, 3):
                with self.subTest(step=step, reads=reads):
                    rs.restart(self)
                    self.assertEqual(self.begun_with(step, reads), "INTERRUPTED_NOTHING_BEGUN")
                    self.assertFalse(sr.status(self.run)["stopped"])
                    self.begin(step)  # the same begin goes on (the writer of this test ends right after its GO)
                    self.assertEqual(self.go, 1)

    def test_four_without_an_answer_end_the_run(self):
        self.assertIn("STEP_FAILED_STOPPED", self.begun_with("secret-provision", 4))
        self.assertTrue(sr.status(self.run)["stopped"])

    def test_a_write_that_is_refused_and_lands(self):
        def write(real, run_id, value):
            real(run_id, value)
            raise sr.Refused("KEYSTORE_WRITE_FAILED")
        self.assertEqual(self.begun_with("secret-provision", 0, write), "INTERRUPTED_NOTHING_BEGUN")
        self.assertFalse(sr.status(self.run)["stopped"])

    def test_a_link_that_says_it_failed_and_may_have_landed(self):
        """Something stands under the name of the record: nobody can say that nothing is begun, and the head stays."""
        step = "secret-provision"
        self.ready(step)
        self.go, real = 0, sr.link

        def link(a, b, *x, **k):
            if re.fullmatch(r"rec-\d+\.json", Path(b).name):
                Path(b).write_bytes(Path(a).read_bytes())
                raise OSError(errno.EIO, "link")
            return real(a, b, *x, **k)
        with patch.object(sr, "link", link):
            got = self.begin(step)
        self.assertEqual(self.go, 0)
        self.assertNotIn("NOTHING_BEGUN", got)
        self.assertTrue(sr.status(self.run)["stopped"])

    def test_a_signal_before_the_head_writes_none(self):
        step = "secret-provision"
        self.ready(step)
        self.go, intents, real, last = 0, [], self.ks.set_head, sr.still_here

        def set_head(run_id, value):
            intents.extend([value] if value.endswith(":UNKNOWN") else [])
            real(run_id, value)

        def here(*a, **k):
            if any(".new-" in n for n in os.listdir(self.run)):
                os.kill(os.getpid(), signal.SIGINT)
            return last(*a, **k)
        with patch.object(self.ks, "set_head", set_head), patch.object(sr, "still_here", here):
            self.assertEqual(self.begin(step), "INTERRUPTED_NOTHING_BEGUN")
        self.assertEqual((self.go, intents), (0, []))


class ATimeBeforeALook(ids.Walk):
    def test_a_new_deployment_with_a_time_that_a_look_disproves(self):
        step, kind = "production-branch-repoint", "repoint"
        for hours, want in ((14, "DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:orchestrator"), (0, None)):
            ev, run, now = self.at(step, kind)
            ev, run = copy.deepcopy(ev), copy.copy(run)
            run.chain = sr.Chain(copy.deepcopy(run.chain[:]), "0" * 64, False)
            for r in run.chain:  # what runs was made days before the run looked
                ((r["facts"] or {}).get("ids") or {}).get("deployment", {}).get("orchestrator", [None, None])[1:] = ["2026-12-01T10:00:00Z"]
            row = ev["services"]["orchestrator"]
            at = dt.datetime.fromisoformat(ev["captured_at"].replace("Z", "+00:00")) - dt.timedelta(hours=hours)
            row.update(deployment_id=rs.deployment_id(), deployment_created_at=at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
            got = self.verify(step, kind, ev, run, now)
            self.assertEqual(got, want, hours)
        self.assertIn("time zone", cp.how_of("DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT:x"))


class AdmissionRun(unittest.TestCase):
    def test_what_only_the_freeze_has_seen_is_not_explained(self):
        """A rollback after sitting 1 and before the plan was frozen."""
        old, new, frozen = (rs.deployment_id() for _ in range(3))
        chain = [{"step": "the freeze", "facts": {"ids": {"deployment": {"legal": [new, "2026-12-20T10:00:00Z"], "seo": [old, "2026-12-01T10:00:00Z"]}}}},
                 {"step": "sitting 1", "facts": {"ids": {"deployment": {"seo": [old, "2026-12-01T10:00:00Z"]}}}}]
        shown = [("deployment", "legal", new, "2026-12-20T10:00:00Z"), ("deployment", "seo", old, "2026-12-01T10:00:00Z")]
        for kind, want in (("admission", [new]), ("sitting", [])):
            run = types.SimpleNamespace(m={"kind": kind, "target": {"project_id": "p", "environment_id": "e", "services": {}, "volumes": {}}}, chain=[])
            with patch.object(sr, "known_before", lambda f, r, run=run: types.SimpleNamespace(m=run.m, chain=chain)):
                self.assertEqual([x["deployment"] for x in sr.deployed_by_nobody(run, frozen, shown)], want)


class Sitting1IsStoppedMeanwhile(rules.SittingOne):
    locals().update(without_tests(rules.SittingOne))

    def test_while_a_question_waited(self):
        """Only the key store took the stop, or its STOP file; the question is declined, or left by Ctrl-C: the admission run is stopped, and no screen says `give the same command again`."""
        for how in ("latch", "file"):
            for left in ("declined", "ctrl-c"):
                with self.subTest(how=how, left=left):
                    rs.restart(self)
                    self.bound(upto="capacity")
                    first = json.loads((self.run / "manifest.json").read_text())["run_id"]

                    def confirm(phrase, how=how, left=left, first=first):
                        if how == "latch":
                            self.ks.set_stop(first)
                        else:
                            (self.run / "STOP").write_text("STOP\n")
                        raise sr.Refused("NOT_APPROVED") if left == "declined" else sr.Interrupted(signal.SIGINT)
                    with patch.object(sr, "confirm", confirm), redirect_stdout(io.StringIO()):
                        got = rules.proof.refused(self.adm, self.d, self.adm_plan, "begin", "capacity")
                    self.assertRegex(got, "^SITTING1_STOPPED")
                    self.assertTrue(sr.status(self.d)["stopped"])

    def test_no_answer_leaves_the_first_refusal(self):
        self.bound(upto="capacity")
        with patch.object(sr, "sitting1_goes_on", side_effect=sr.Refused("KEYSTORE_READ_FAILED")), patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")), redirect_stdout(io.StringIO()):
            self.assertEqual(rules.proof.refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "NOT_APPROVED")
        self.assertFalse(sr.status(self.d)["stopped"])


class TheQuestion(unittest.TestCase):
    def test_it_promises_what_is_true(self):
        for text in (sr.WHAT_ELSE, sr.NOTHING_BY_HAND):
            self.assertIn("type NO (not Ctrl-C)", " ".join(text.split()))
            self.assertNotIn("type anything else", text)
        self.assertIn("only the right words with a slip in them count as nothing: then nothing is written down", sr.NOTHING_BY_HAND)


class Init(late.seven.Base):
    def init(self, name):
        d = self.run.parent / name
        d.mkdir(mode=0o700)
        out = io.StringIO()
        sr._reset_snapshot()
        with redirect_stdout(out):
            sr.main(["init", "--run", str(d), "--plan", str(self.plan)])
        return d, json.loads(out.getvalue()[out.getvalue().index("{"):].split("\n}\n")[0] + ("" if out.getvalue().rstrip().endswith("}") else "\n}"))

    def test_a_disk_that_does_not_confirm(self):
        real, armed = sr.fsync_dir, []

        def fsync_dir(d):
            if (Path(d) / sr.MANIFEST).exists():
                armed.append(d)
                raise OSError(errno.EIO, "fsync")
            return real(d)
        with patch.object(sr, "fsync_dir", fsync_dir):
            d, said = self.init("one")
        self.assertTrue(armed)
        self.assertEqual((said["run"], said["the_disk_did_not_confirm_it"]), ("INITIALISED", "OSError"))
        self.assertEqual(said["plan_copy"], str(d / "plan.json"))  # it stands there
        self.assertNotIn("the_disk_did_not_confirm_it", self.init("two")[1])

    def test_a_refusal_after_the_run_was_made_says_so(self):
        with patch.object(sr.Command, "look_at_sitting1", side_effect=sr.Refused("KEYSTORE_READ_FAILED")), self.assertRaises(sr.Refused) as no:
            self.init("one")
        self.assertEqual(no.exception.stands, "initialised")
        self.assertIn("do not give init again", cp.STANDS["initialised"])
        with patch.object(sr, "create_manifest", side_effect=sr.Refused("KEYSTORE_READ_FAILED")), self.assertRaises(sr.Refused) as no:
            self.init("two")
        self.assertIsNone(no.exception.stands)


if __name__ == "__main__":
    unittest.main()
