"""Round 21, item A and D (J9, J12, J17, J19, J23): the file of the repoint's begin is a claim. Whatever it says wrongly, begin refuses it with
nothing begun, or the truthful close still passes, with one question for each service that differs; and a changed image does not get
through by the same door. Synthetic data only."""
import contextlib
import copy
import datetime as dt
import io
import itertools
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
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round19_ids as r19  # noqa: E402
import test_gate5_runner2_round20_slips as slips  # noqa: E402

CONFIRM = sr.confirm  # the real one: the fixtures replace it
refused, stamp, when = r18.refused, r19.stamp, slips.when
REPOINT = "production-branch-repoint"
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
KEYS = ("deployment_commit", "image_sha256", "deployment_id", "deployment_created_at")
LOOK, NAME = "typed: the last 12 characters of its digest, looked up on Railway", "typed: REPLACE and the name of the service"


def made(n, minutes, image=None):
    """A deployment of a service: the row Railway shows, created so many minutes ago."""
    at = sr.stamp(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes))
    return {"deployment_commit": rs.PRODUCTION, "image_sha256": image or rs.IMAGES[n], "deployment_id": str(uuid.uuid4()), "deployment_created_at": at}


class Commands(r18.Base):
    """The real commands, with an operator who types what is asked and looks up on Railway what the screen tells to look up."""

    def setUp(self):
        super().setUp()
        for p in (patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "confirm", CONFIRM), patch.object(sr, "ask", self.typed)):
            self.enterContext(p)
        self.asked, self.railway, self.answer = [], {}, lambda prompt, right: right
        self.new_run("baseline", "decisions")
        self.seen_at_baseline = {n: {"deployment_commit": rs.PRODUCTION, "image_sha256": rs.IMAGES[n], "deployment_id": i, "deployment_created_at": at}
                                 for n, (i, at) in rs.running(self.frozen).items()}

    def typed(self, prompt):
        if prompt.startswith("Last 12"):
            i = prompt[:-2].split()[-1]
            self.asked.append("look " + i)
            return self.answer(prompt, self.railway[i][-12:])
        phrase = prompt.split('"')[1]
        if phrase.startswith("REPLACE"):
            self.asked.append(" ".join(phrase.split()[:2]))
            return self.answer(prompt, phrase)
        return phrase

    def begin(self, rows, path=rs.LEDGER_LOG, status="SUCCESS"):
        ev = {"captured_at": rs.captured_at(), "ledger_log_path": path, "services": {n: {**rows[n], "deployment_status": status} for n in FOUR}}
        with rs.before_the_merge():
            return refused(self.call, "begin", REPOINT, "--evidence", self.ev(ev))

    def finish(self, before, after=None, change=lambda ev: None):
        """The close with the truth of what ran at the begin and what runs now."""
        for r in (*before.values(), *(after or {}).values()):
            self.railway.setdefault(r["deployment_id"], r["image_sha256"])
        ev = T.repoint(self.frozen)
        for n in FOUR:
            ev["services"][n].update((after or before)[n], before=before[n])
        change(ev)
        self.asked.clear()
        self.out = io.StringIO()
        return refused(self.close, REPOINT, ev)

    def merge(self, now):
        """The next step, by its real commands: what the wrong record used to block."""
        rows = {n: {"source_repo": "DarksiedCEO/zbm-zbc", "source_branch": "production", **now[n], "captured_at": rs.captured_at()} for n in FOUR}
        self.assertIsNone(refused(self.call, "begin", "merge"))
        for r in rows.values():
            r["captured_at"] = rs.captured_at()
        self.assertIsNone(refused(self.close, "merge", T.merge_evidence(rows)))
        self.assertEqual(self.status_of("merge"), "PASS")

    def record(self):
        m, sha = sr.load_manifest(self.run)
        return sr.chain_record(sr._load_chain(self.run, m, sha), REPOINT, "PASS")


class Replaced(Commands):
    def test_a_failed_deployment_typed_as_running(self):
        """J9: the whole row of a newer deployment that failed, in the file of the begin."""
        truth, failed = self.seen_at_baseline, made("ledger", 5, "9" * 64)
        self.assertEqual(self.begin({**truth, "ledger": failed}, status="FAILED"), "IMAGES_BEFORE_NOT_RUNNING:detection:FAILED:TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS")
        self.assertIsNone(self.status_of(REPOINT))
        self.assertIsNone(self.begin({**truth, "ledger": failed}))
        self.assertIsNone(self.finish(truth))
        self.assertEqual(self.asked, ["look " + truth["ledger"]["deployment_id"]])
        r = self.record()
        self.assertEqual({k: v["confirmed_by"] for k, v in r["facts"]["images_replaced"].items()}, {"ledger": LOOK})
        self.assertIn("REPLACED for ledger", r["note"])
        self.assertEqual(r["facts"]["ids"]["deployment"]["ledger"], [truth["ledger"]["deployment_id"], truth["ledger"]["deployment_created_at"]])
        self.merge(truth)

    def test_two_rows_swapped_after_a_redeploy_of_both(self):
        """J23: two services were redeployed since the baseline and their whole rows are swapped; after the begin both are redeployed once more."""
        truth = {**self.seen_at_baseline, "ledger": made("ledger", 6), "detection": made("detection", 5)}
        self.assertIsNone(self.begin({**truth, "ledger": truth["detection"], "detection": truth["ledger"]}))
        now = {**truth, "ledger": made("ledger", 0), "detection": made("detection", 0)}
        self.assertIsNone(self.finish(truth, now))
        self.assertEqual(self.asked, ["look " + truth[n]["deployment_id"] for n in ("detection", "ledger")])
        self.merge(now)

    def test_a_redeploy_between_the_file_and_the_begin(self):
        """The file was right and out of date: another deployment, the same image: the name of the service is enough."""
        self.assertIsNone(self.begin(self.seen_at_baseline))
        truth = {**self.seen_at_baseline, "ledger": made("ledger", 1)}
        self.assertIsNone(self.finish(truth))
        self.assertEqual(self.asked, ["REPLACE ledger"])
        self.assertEqual(self.record()["facts"]["images_replaced"]["ledger"]["confirmed_by"], NAME)
        self.merge(truth)

    def test_the_right_files_ask_nothing(self):
        self.assertIsNone(self.begin(self.seen_at_baseline))
        now = {**self.seen_at_baseline, "ledger": made("ledger", 0)}
        self.assertIsNone(self.finish(self.seen_at_baseline, now))
        self.assertEqual((self.asked, "images_replaced" in self.record()["facts"]), ([], False))
        self.merge(now)

    def test_a_changed_image_does_not_get_through(self):
        """The build after the commit gave the Ledger another image, and the operator copied the NEW digest into both rows of the close. That looks
        exactly like a wrong file of the begin. The answer is on Railway only: an honest look refuses, and the step stays open."""
        truth = self.seen_at_baseline
        self.assertIsNone(self.begin(truth))
        self.railway[truth["ledger"]["deployment_id"]] = truth["ledger"]["image_sha256"]
        rebuilt = {**truth, "ledger": made("ledger", 0, "9" * 64)}
        lie = {**truth, "ledger": {**truth["ledger"], "image_sha256": "9" * 64}}
        self.assertEqual(self.finish(lie, rebuilt), "REPLACEMENT_NOT_CONFIRMED:ledger")
        self.assertEqual((self.status_of(REPOINT), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        self.assertEqual(self.finish(truth, rebuilt), "REPOINT_IMAGE_CHANGED:ledger")
        again = {**truth, "ledger": made("ledger", 0)}  # the deployment of before, redeployed: its image runs again
        self.assertIsNone(self.finish(truth, again))
        self.assertEqual(self.asked, [])
        self.merge(again)

    def test_what_the_screen_shows_and_does_not_show(self):
        truth, wrong = self.seen_at_baseline, "9" * 52 + "abcdefabcdef"
        self.assertIsNone(self.begin({**truth, "ledger": {**truth["ledger"], "image_sha256": wrong}}))
        texts = []
        self.answer = lambda prompt, right: texts.append(self.out.getvalue() + prompt) or right
        self.assertIsNone(self.finish(truth))
        right = truth["ledger"]["image_sha256"]
        for x in (right, wrong):
            self.assertIn(x[:52] + "*" * 12, texts[0])
            self.assertNotIn(x[52:], texts[0])
        for said in (truth["ledger"]["deployment_id"], '"service": "ledger"', "An image that was changed looks exactly like this", "on Railway now", "last 12 characters"):
            self.assertIn(said, texts[0])

    def test_any_other_answer_leaves_the_step_open(self):
        truth = self.seen_at_baseline
        wrong = {**truth, "ledger": {**truth["ledger"], "image_sha256": "9" * 64}, "detection": made("detection", 1)}
        self.assertIsNone(self.begin(wrong))

        def nobody(prompt, right):
            raise sr.Refused("NOT_APPROVED")  # Ctrl-D

        def no_terminal(prompt, right):
            raise sr.Refused("TERMINAL_REQUIRED")
        for answer, code in ((lambda p, r: "", "REPLACEMENT_NOT_CONFIRMED:detection"), (lambda p, r: r[:-1], "REPLACEMENT_NOT_CONFIRMED:detection"),
                             (lambda p, r: r if r.startswith("REPLACE") else r[1:], "REPLACEMENT_NOT_CONFIRMED:ledger"),
                             (lambda p, r: r if r.startswith("REPLACE") else "9" * 12, "REPLACEMENT_NOT_CONFIRMED:ledger"),
                             (nobody, "REPLACEMENT_NOT_CONFIRMED:detection"), (no_terminal, "TERMINAL_REQUIRED")):
            self.answer = answer
            self.assertEqual(self.finish(truth), code)
            self.assertEqual((self.status_of(REPOINT), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        self.answer = lambda p, r: r if r.startswith("REPLACE") else "  " + r.upper() + " "  # typed another way, the same digits
        self.assertIsNone(self.finish(truth))

    def test_the_path_of_the_ledger(self):
        """J12: another path in production means the plan would open a new, empty ledger: asked before anything is begun, and again at the close."""
        for path, code in (("/data/ledger/other.jsonl", "LEDGER_LOG_PATH_NOT_THE_PLANS"), ("/data/ledger.jsonl", "LEDGER_LOG_PATH_NOT_THE_PLANS"),
                           ("/tmp/ledger.jsonl", "LEDGER_LOG_PATH_NOT_ON_VOLUME"), ("/data/../data/ledger/ledger.jsonl", "LEDGER_LOG_PATH_NOT_ON_VOLUME"), (None, "LEDGER_LOG_PATH_NOT_ON_VOLUME")):
            self.assertEqual(self.begin(self.seen_at_baseline, path), code)
            self.assertIsNone(self.status_of(REPOINT))
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            ev = self.ev({"captured_at": rs.captured_at(), "ledger_log_path": "/data/x", "services": {n: {**r, "deployment_status": "SUCCESS"} for n, r in self.seen_at_baseline.items()}})
            with self.assertRaises(sr.Refused) as e:
                sr.main(["begin", REPOINT, "--run", str(self.run), "--plan", str(self.plan), "--evidence", ev])
        self.assertEqual([(m["in_your_file"], m["ledger_switch_will_set"]) for m in e.exception.more], [("/data/x", "/data/ledger/ledger.jsonl")])
        self.assertIsNone(self.begin(self.seen_at_baseline))
        self.assertEqual(self.finish(self.seen_at_baseline, change=lambda ev: ev["ledger"].update(ledger_log_path="/data/ledger/new.jsonl")), "LEDGER_LOG_PATH_NOT_THE_PLANS")
        self.assertIsNone(self.finish(self.seen_at_baseline))
        self.assertIn("LEDGER_LOG_PATH /data/ledger/ledger.jsonl", self.record()["note"])

    def test_the_source_put_back_and_a_new_run(self):
        """While the repoint is only begun, its own rollback and a new run from a new baseline are a way out: with the old run left open, and with it
        closed FAIL. Nothing of the old run stands in the way of the new one."""
        for how in ("left open", "closed FAIL"):
            self.new_run("baseline", "decisions")
            self.assertIsNone(self.begin(self.seen_at_baseline))
            if how == "closed FAIL":
                self.assertEqual(refused(self.call, "close", REPOINT, "--result", "FAIL"), None)
            self.run = self.root / ("second-" + how.replace(" ", "-"))
            self.run.mkdir(mode=0o700)
            now = {n: made(n, 1) for n in FOUR}  # the rollback redeployed them
            b = copy.deepcopy(self.baseline)
            self.assertIsNone(refused(self.call, "begin", "baseline"))
            b["captured_at"] = rs.captured_at()
            for x in b["services"]:
                if x["service"]["name"] in FOUR:
                    r = now[x["service"]["name"]]
                    x["latestDeployment"] = {"id": r["deployment_id"], "at": r["deployment_created_at"], "status": "SUCCESS"}
            self.assertIsNone(refused(self.close, "baseline", b))
            with patch.object(sr, "confirm_decisions", lambda rows: {r["id"]: sr.decision_fp(r) for r in rows}):
                self.assertIsNone(refused(self.call, "begin", "decisions"))
            self.assertIsNone(self.begin(now))
            self.assertIsNone(self.finish(now))
            self.merge(now)


class EveryWrongFile(slips.Slips):
    """The class: each of the four rows of the begin file is any real deployment's, or has one field wrong; one and two services at once; with and
    without a deployment after the begin. Begin refuses, or the true close passes and asks about exactly the services that differ."""
    test_the_list_of_begin_files_is_complete = test_the_honest_files_finish = test_after_one_slip_the_right_files_finish = None
    test_a_wrong_time_of_a_deployment_the_run_had_not_seen = test_after_one_slip_in_a_close_file_the_right_files_finish = None

    def production_beside(self, export, rows):
        """The close files here are the truth, so production shows the same deployments."""
        for n, i, at in rows:
            next(s for s in export["services"] if s["service"]["name"] == n)["latestDeployment"].update(id=i, at=at)
        return export

    def rows(self, n, truth, others, at):
        """name of the case -> (the row given for service n, does its digest differ from the truth)."""
        mine = truth[n]
        failed = {**mine, "deployment_id": str(uuid.uuid4()), "deployment_created_at": at, "image_sha256": "9" * 64}
        out = {"a newer one that failed": failed, "a newer one, same image": {**failed, "image_sha256": mine["image_sha256"]},
               "an older one": {**failed, "deployment_created_at": "2026-11-01T00:00:00Z"}, "a wrong digest": {**mine, "image_sha256": "8" * 64},
               "a wrong id": {**mine, "deployment_id": mine["deployment_id"][:-1] + ("0" if mine["deployment_id"][-1] != "0" else "1")},
               "a wrong time": {**mine, "deployment_created_at": stamp(when(mine["deployment_created_at"]) + dt.timedelta(seconds=1))},
               "a fifth service's digest": {**mine, "image_sha256": others}}
        out.update({"the row of " + m: truth[m] for m in FOUR if m != n})
        return out

    def test_begin_refuses_or_the_truth_passes(self):
        good, run0, _ = self.at(REPOINT, "images_before")
        begin_at = stamp(when(good["captured_at"]) - dt.timedelta(milliseconds=1))
        legal = self.frozen["preserve"]["legal"]["source_image"].rsplit(":", 1)[1]
        counted = {"refused": 0, "asked": 0, "silent": 0}
        for redeployed in (False, True):  # a deployment of every service between the baseline and the begin, unknown to the run
            truth = {n: {k: r[k] for k in KEYS} for n, r in good["services"].items()}
            if redeployed:
                for i, n in enumerate(FOUR):
                    truth[n].update(deployment_id=str(uuid.uuid4()), deployment_created_at=stamp(when(good["captured_at"]) - dt.timedelta(seconds=61, milliseconds=9 - i)))  # round 23 (N27): more than the clock's allowance
            cases = {n: self.rows(n, truth, legal, begin_at) for n in FOUR}
            for names in [*itertools.combinations(FOUR, 1), *itertools.combinations(FOUR, 2)]:
                for picked in itertools.product(*[cases[n] for n in names]):
                    given = {**truth, **{n: cases[n][c] for n, c in zip(names, picked)}}
                    ev = {**copy.deepcopy(good), "services": {n: {**r, "deployment_status": "SUCCESS"} for n, r in given.items()}}
                    facts = self.accepted(REPOINT, "images_before", ev)
                    if facts is None:
                        counted["refused"] += 1
                        continue
                    differs = {n: LOOK if given[n]["image_sha256"] != truth[n]["image_sha256"] else NAME for n in names if given[n] != truth[n]}
                    for later in (False, True):
                        close, run, now = self.at(REPOINT, "repoint")
                        for n in FOUR:
                            new = {"deployment_id": str(uuid.uuid4()), "deployment_created_at": close["captured_at"]} if later else {}
                            close["services"][n].update({**truth[n], **new}, before=dict(truth[n]))
                        run = copy.copy(run)
                        run.chain = sr.Chain([{**r, "facts": {**(r["facts"] or {}), **facts}} if (r["step"], r["status"]) == (REPOINT, "UNKNOWN") else r for r in run.chain], "0" * 64, False)
                        got = self.facts_of(REPOINT, "repoint", close, run, now)
                        self.assertIsNotNone(got, (names, picked, redeployed, later))
                        self.assertEqual({n: x["confirmed_by"] for n, x in got.get("images_replaced", {}).items()}, differs, (names, picked))
                        self.assertEqual(got["images"], {n: r["image_sha256"] for n, r in truth.items()})
                    counted["asked" if differs else "silent"] += 1
        self.assertGreater(counted["refused"], 500)
        self.assertGreater(counted["asked"], 100)

    def test_a_baseline_with_the_same_slip(self):
        """The baseline export showed a deployment that never ran the service (created later): the true row of the close is older than that. Asked, not refused;
        what runs now is newer than both (one more deployment)."""
        close, run, now = self.at(REPOINT, "repoint")
        r = close["services"]["ledger"]
        true = when(r["before"]["deployment_created_at"])
        later = stamp(true + (when(close["captured_at"]) - true) / 2)
        chain = copy.deepcopy(run.chain[:])
        for rec in chain:
            ids = ((rec["facts"] or {}).get("ids") or {}).get("deployment") or {}
            if "ledger" in ids and rec["step"] == "baseline":
                ids["ledger"] = [str(uuid.uuid4()), later]
                ids["legal"] = [close["services"]["detection"]["before"]["deployment_id"], later]
        run = copy.copy(run)
        run.chain = sr.Chain(chain, "0" * 64, False)
        for n in ("ledger", "detection"):
            close["services"][n].update(deployment_id=str(uuid.uuid4()), deployment_created_at=close["captured_at"])
        got = self.facts_of(REPOINT, "repoint", close, run, now)
        self.assertEqual({n: [(d["field"], d["source"]) for d in x["differs"]] for n, x in got["images_replaced"].items()},
                         {"ledger": [("deployment_id", "baseline")], "detection": [("deployment_id", "baseline")]})

    def test_what_still_refuses(self):
        t = self.frozen["target"]
        for change, code in (
                (lambda r, e: r["before"].update(image_sha256="8" * 64), "REPOINT_IMAGE_CHANGED:ledger"),
                (lambda r, e: r["before"].update(deployment_commit="0" * 40), "REPOINT_COMMIT:ledger"),
                (lambda r, e: r["before"].update(deployment_id="x"), "READBACK_DEPLOYMENT_ID:ledger"),
                (lambda r, e: r["before"].update(deployment_created_at="yesterday"), "DEPLOYMENT_CREATED_AT_INVALID:ledger"),
                (lambda r, e: r["before"].update(deployment_id=t["services"]["legal"]), "ID_IS_A_SERVICE_ID:deployment:ledger"),
                (lambda r, e: r["before"].update(deployment_id=t["volumes"]["ledger"]), "ID_IS_A_VOLUME_ID:deployment:ledger"),
                (lambda r, e: r["before"].update(deployment_id=e["services"]["detection"]["deployment_id"]), "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT"),
                (lambda r, e: r.update(deployment_id=r["before"]["deployment_id"]), "DEPLOYMENT_CREATED_AT_CHANGED:ledger"),
                (lambda r, e: r["before"].update({k: r[k] for k in KEYS}, deployment_created_at="2026-12-01T00:00:00Z"), "DEPLOYMENT_CREATED_AT_CHANGED:ledger"),
                (lambda r, e: r["before"].update(deployment_id=str(uuid.uuid4()), deployment_created_at=e["captured_at"]), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:ledger"),
                (lambda r, e: r["before"].pop("image_sha256"), "REPOINT_SCHEMA:ledger"), (lambda r, e: r.pop("before"), "REPOINT_SCHEMA:ledger"),
                (lambda r, e: r["before"].update(image_sha256=1), "REPOINT_SCHEMA:ledger")):
            ev, run, now = self.at(REPOINT, "repoint")
            change(ev["services"]["ledger"], ev)
            self.assertEqual(self.verify(REPOINT, "repoint", ev, run, now), code)

    def test_an_image_of_another_service(self):
        """J19 and J17: every image the plan names, in every row of the begin, of the close, and as the portal's."""
        images = {n: p["source_image"].rsplit(":", 1)[1] for n, p in self.frozen["preserve"].items() if p.get("source_image")}
        self.assertGreater(len(images), 3)
        for owner, x in images.items():
            for n in FOUR:
                ev, run, now = self.at(REPOINT, "images_before")
                ev["services"][n]["image_sha256"] = x
                code = self.verify(REPOINT, "images_before", ev, run, now)
                self.assertRegex(code, "^IMAGE_DIGEST_OF_ANOTHER_SERVICE:" + n + ":.*" + owner)
                ev, run, now = self.at(REPOINT, "repoint")
                for r in (ev["services"][n], ev["services"][n]["before"]):
                    r["image_sha256"] = x
                self.assertEqual(self.verify(REPOINT, "repoint", ev, run, now), code)
        for owner, x in {**images, **{n: r["image_sha256"] for n, r in self.at(REPOINT, "images_before")[0]["services"].items()}}.items():
            ev, run, now = self.at("capacity", "capacity")
            slips.svc(ev["end_state_export"], "client-portal")["config"]["source"]["image"] = "ghcr.io/x/portal@sha256:" + x
            self.assertRegex(self.verify("capacity", "capacity", ev, run, now), "^IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:.*" + owner)

    def test_images_of_the_baseline_and_of_the_phases(self):
        """The Ledger's owner image comes with ledger-switch only; another service's old image was in the baseline only."""
        ev, run, now = self.at("capacity", "capacity")
        slips.svc(ev["end_state_export"], "client-portal")["config"]["source"]["image"] = "ghcr.io/x/portal@sha256:" + T.LEDGER_OWNER_SHA
        self.assertEqual(self.verify("capacity", "capacity", ev, run, now), "IMAGE_DIGEST_OF_ANOTHER_SERVICE:client-portal:ledger")
        frozen = copy.deepcopy(self.frozen)
        frozen["preserve"]["legal"]["source"]["image"] = "ghcr.io/x/legal@sha256:" + "7" * 64
        self.assertEqual(refused(sr.image_of_its_own, {"detection": "7" * 64}, frozen), "IMAGE_DIGEST_OF_ANOTHER_SERVICE:detection:legal")

    def test_every_value_the_plan_also_sets_is_compared_with_it(self):
        """The class of J12, from the plan itself: every leaf of the honest evidence that holds a value one of the plan's operations sets, replaced by
        another value of the same form, refuses."""
        sets = set()

        def values(o):
            for v in o.values() if type(o) is dict else o if type(o) is list else ():
                if type(v) in (dict, list):
                    yield from values(v)
                elif type(v) is str and len(v) >= 6:
                    yield v
        for p in self.frozen["phases"]:
            for o in p.get("operations", ()):
                sets |= set(values({k: v for k, v in o["arguments"].items() if not k.endswith("Id")}))
        met, open_ = set(), set()
        for step, kind, good, run, now in self.seen:
            if type(good) is not dict or "environment" in good:
                continue  # an export is compared whole (its own tests)
            for path in slips.leaves({k: v for k, v in good.items() if "export" not in k}):
                v = slips.got(good, path)
                if type(v) is str and v in sets:
                    ev = copy.deepcopy(good)
                    slips.put(ev, path, v[:-1] + ("0" if v[-1] != "0" else "1"))
                    met.add((kind, path[-1]))
                    if self.verify(step, kind, ev, run, now) is None:
                        open_.add((step, path))
        self.assertEqual(open_, set())
        self.assertLessEqual({("images_before", "ledger_log_path"), ("repoint", "ledger_log_path"), ("repoint", "source_branch"), ("schedule", "cron")}, met)

    def test_a_begin_record_without_the_claim_refuses_by_name(self):
        close, run, now = self.at(REPOINT, "repoint")
        for change in (lambda f: f.pop("images_claimed"), lambda f: f.update(images_claimed=None), lambda f: f["images_claimed"].pop("ledger"), lambda f: f.pop("images_captured_at")):
            chain = copy.deepcopy(run.chain[:])
            change(next(r["facts"] for r in chain if (r["step"], r["status"]) == (REPOINT, "UNKNOWN")))
            broken = copy.copy(run)
            broken.chain = sr.Chain(chain, "0" * 64, False)
            self.assertEqual(self.verify(REPOINT, "repoint", close, broken, now), "IMAGES_BEFORE_NOT_RECORDED")

    def test_the_ids_of_the_claim_are_not_known(self):
        ev, run, now = self.at(REPOINT, "images_before")
        i = ev["services"]["ledger"]["deployment_id"] = str(uuid.uuid4())
        ev["services"]["ledger"]["deployment_created_at"] = stamp(when(ev["captured_at"]) - dt.timedelta(milliseconds=1))
        facts = self.accepted(REPOINT, "images_before", ev)
        self.assertEqual(set(facts), {"images_claimed", "images_captured_at", "ledger_log_path"})
        self.assertIn(i, json.dumps(facts))
        run = copy.copy(run)
        run.chain = sr.Chain([*run.chain, {**run.chain[-1], "step": REPOINT, "status": "UNKNOWN", "facts": facts}], "0" * 64, False)
        self.assertNotIn(i, [x[2] for x in sr.known_ids(run)])


if __name__ == "__main__":
    unittest.main()
