"""Round 20 (coordinator's probe h4.py): one honest slip in one field of a file given at a BEGIN. Either begin refuses it, with nothing
begun, or the RIGHT files afterwards finish the sitting: at once, or by the way out the refusal names, which is executed here. Every
later evidence of the honest walk is judged against the records the slip left. Synthetic data only."""
import copy
import datetime as dt
import re
import sys
import unittest
import uuid
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round19_ids as r19  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402

stamp, when, svc, export_of = r19.stamp, run20.when, run20.svc, run20.export_of
REPOINT = "production-branch-repoint"
BEGIN_FILES = {(REPOINT, "images_before"), ("closed-configuration", "converge"), ("secret-provision", "inventory"), ("secret-commit", "compliance_guard"),
               ("secret-commit", "writer_export"), ("compliance-commission", "commission_guard")}
SECOND = dt.timedelta(seconds=1)


def leaves(o, path=()):
    if type(o) is dict and o:
        for k, v in o.items():
            yield from leaves(v, (*path, k))
    elif type(o) is list and o and type(o[0]) is dict:
        for i, v in enumerate(o):
            yield from leaves(v, (*path, i))
    else:
        yield path


def slips(v):
    """What one wrong copy makes of a value."""
    if type(v) is bool:
        return [not v]
    if type(v) is int:
        return [v + 1]
    if type(v) is list:
        return [v[1:], v + ["ZZ_NEW"]] if v else [["ZZ_NEW"]]
    if type(v) is not str:
        return ["x"]
    if re.fullmatch(r"\d{4}-\d\d-\d\dT.*", v):
        return [stamp(when(v) + d) for d in (SECOND, -SECOND, dt.timedelta(minutes=5), -dt.timedelta(days=1))]
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}|[0-9a-f-]{36}", v):
        return [v[:-1] + ("0" if v[-1] != "0" else "1")]
    return [v + "x"]


def put(o, path, value):
    for k in path[:-1]:
        o = o[k]
    o[path[-1]] = value


def got(o, path):
    for k in path:
        o = o[k]
    return o


class Slips(run20.Base):
    def setUp(self):
        self.enterContext(rs.before_the_merge())  # once for a whole test

    def accepted(self, step, kind, ev):
        """The facts a begin with this file records, or None when it refuses."""
        _, run, now = self.at(step, kind)
        try:
            with rs.before_the_merge():
                facts = sr.verify_facts(kind, ev, run.d, self.frozen, step=step, ctx=run, now=now)[1] or {}
                if kind == "converge":
                    facts = {**facts, "converge_roles": sr.converge_roles(sr.converge_begin(ev, self.frozen, run, now)[0])}
        except sr.Refused:
            return None
        return facts

    def rest(self, step, facts, change=lambda step, kind, ev: ev, status="UNKNOWN"):
        """Every evidence given after this begin, judged with the record the slip left: [(step, kind, refusal)] of those refused."""
        out, on = [], False
        for s, k, ev, run, now in self.seen:
            if status == "PASS" and s == step:
                on = True
                continue  # the files of a closed step were judged: what follows is another step's
            on = on or (s == step and (s, k) not in BEGIN_FILES)
            if not on:
                continue
            run = copy.copy(run)
            run.chain = sr.Chain([{**r, "facts": {**(r["facts"] or {}), **facts}} if (r["step"], r["status"]) == (step, status) else {**r} for r in run.chain], "0" * 64, False)
            self.carry(run, change)
            r = self.verify(s, k, change(s, k, copy.deepcopy(ev)), run, now)
            if r is not None:
                out.append((s, k, r))
        return out

    def carry(self, run, change):
        """The records of the steps between hold what the changed evidence showed."""
        moved = getattr(change, "moved", None)
        if moved:
            name, new, since = moved
            for r in run.chain:
                ids = ((r["facts"] or {}).get("ids") or {}).get("deployment") or {}
                if ids.get(name) == since and when(r["at"]) > when(new[1]):
                    r["facts"] = {**r["facts"], "ids": {**r["facts"]["ids"], "deployment": {**ids, name: list(new)}}}

    def shows(self, step, name, new, since=None):
        """Every file given after this begin (or close) shows `new` ([id, creation time]) in place of the deployment that ran then."""
        since = since or self.newest(self.at(step, dict(BEGIN_FILES)[step])[1], name)

        def change(s, k, ev):
            if type(ev) is not dict:
                return ev
            rows = [(ev["services"][name], "deployment_id", "deployment_created_at")] if type(ev.get("services")) is dict and name in ev["services"] else []
            if "environment" in ev or any(type(v) is dict and "environment" in v for v in ev.values()):
                rows = [(x["latestDeployment"], "id", "at") for x in export_of(ev)["services"] if x["service"]["name"] == name and x["latestDeployment"]]
            for row, i, at in rows:
                if row[i] == since[1]:
                    row.update({i: new[0], at: new[1]})
            return ev
        change.moved = (name, new, [since[1], since[2]])
        return change

    def test_the_list_of_begin_files_is_complete(self):
        steps = {s["name"]: s for s in run20.K.sitting_runner.STEPS}
        self.assertEqual({(n, s[k]) for n, s in steps.items() for k in ("pre", "pre_export") if s[k]}, BEGIN_FILES)

    def test_the_honest_files_finish(self):
        for step, kind in sorted(BEGIN_FILES):
            self.assertEqual(self.rest(step, self.accepted(step, kind, self.at(step, kind)[0])), [], (step, kind))

    def tried(self, kind, ev):
        """Every leaf of a small file; of an export one of each shape, and each service's deployment."""
        seen = set()
        for path in leaves(ev):
            shape = tuple("#" if type(k) is int else k for k in path)
            if "environment" in ev and "latestDeployment" not in path:
                if shape in seen or path[0] == "captured_at":
                    continue
                seen.add(shape)
            yield path

    def test_after_one_slip_the_right_files_finish(self):
        n, open_, outs = 0, 0, set()
        for step, kind in sorted(BEGIN_FILES):
            good = self.at(step, kind)[0]
            for path in self.tried(kind, good):
                for wrong in slips(got(good, path)):
                    ev = copy.deepcopy(good)
                    put(ev, path, wrong)
                    n += 1
                    facts = self.accepted(step, kind, ev)
                    if facts is None:
                        continue
                    open_ += 1
                    left = self.rest(step, facts)
                    if not left:
                        continue
                    with self.subTest(step=step, kind=kind, path=path, wrong=str(wrong)[:40]):
                        code = left[0][2].split(":")[0]
                        outs.add((kind, path[-1], code))
                        self.assertEqual(self.rest(step, facts, self.looked_again), [])
        self.assertGreater(n, 400)
        self.assertGreater(open_, 20)
        # one field can leave a wrong record behind: a digest (the time of a deployment only a new one: the next test)
        self.assertEqual(outs, {("images_before", "image_sha256", "REPOINT_IMAGE_DISAGREES")})

    def test_a_wrong_time_of_a_deployment_the_run_had_not_seen(self):
        """Something deployed a service between two files, and the begin file has its id with a wrong creation time. The right time later
        refuses (DEPLOYMENT_CREATED_AT_CHANGED); the way out, one more deployment of that service, finishes the sitting."""
        n, second = 0, dt.timedelta(seconds=1)
        for step, kind in sorted(BEGIN_FILES):
            good, run, _ = self.at(step, kind)
            if "deployment" not in str(good).lower() or "guard" in kind:
                continue
            export = "environment" in good or any(type(v) is dict and "environment" in v for v in good.values())
            for name in ("ledger", "finance") if export else list(good["services"]):
                captured = when((export_of(good) if export else good)["captured_at"])
                true, i = captured - dt.timedelta(milliseconds=1500), str(uuid.uuid4())
                for slip in (dt.timedelta(0), second):
                    ev = copy.deepcopy(good)
                    if export:
                        svc(export_of(ev), name)["latestDeployment"].update(id=i, at=stamp(true + slip))
                    else:
                        ev["services"][name].update(deployment_id=i, deployment_created_at=stamp(true + slip))
                    facts = self.accepted(step, kind, ev)
                    self.assertIsNotNone(facts, (step, name))
                    left = self.rest(step, facts, self.shows(step, name, [i, stamp(true)]))
                    n += 1 if slip and left else 0
                    with self.subTest(step=step, name=name, slip=str(slip)):
                        self.assertEqual([r[2] for r in left[:1]], ["DEPLOYMENT_CREATED_AT_CHANGED:" + name] if slip and left else [])
                        begun = self.begun(next(r for s, k, _, r, _ in self.seen if s == step and (s, k) not in BEGIN_FILES), step)
                        again = [str(uuid.uuid4()), stamp(begun + dt.timedelta(milliseconds=5))]
                        self.assertEqual(self.rest(step, facts, self.shows(step, name, again)), [])
        self.assertEqual(n, 3)  # where the slipped time is met again before that service is deployed anyway

    def test_after_one_slip_in_a_close_file_the_right_files_finish(self):
        """The same for every file a step closes with. Only a deployment (its id or its creation time) is compared with a later file; one
        more deployment of that service is the way out, and it finishes the sitting."""
        n, outs = 0, set()
        for step, kind, good, run, now in self.seen:
            if (step, kind) in BEGIN_FILES or type(good) is not dict:
                continue
            honest, shapes = self.facts_of(step, kind, good, run, now), set()
            for path in leaves(good):
                shape = tuple("#" if type(k) is int else k for k in path)
                if "latestDeployment" in path:  # two of the twelve services: one a later step deploys, one it does not
                    if got(good, path[:path.index("latestDeployment")])["service"]["name"] not in ("finance", "detection"):
                        continue
                elif "#" in shape:
                    if shape in shapes:
                        continue
                    shapes.add(shape)
                for wrong in slips(got(good, path))[:1]:
                    ev = copy.deepcopy(good)
                    put(ev, path, wrong)
                    n += 1
                    facts = self.facts_of(step, kind, ev, run, now)
                    if facts is None or facts == honest:
                        continue
                    left = self.rest(step, facts, status="PASS")
                    if not left:
                        continue
                    row = got(good, path[:-1])
                    exported = "latestDeployment" in path
                    name = got(good, path[:-2])["service"]["name"] if exported else path[1]
                    since = ["", row["id"], row["at"]] if exported else ["", row["deployment_id"], row["deployment_created_at"]]
                    with self.subTest(step=step, path=path, wrong=str(wrong)[:40]):
                        key = (step, "time" if path[-1] in ("at", "deployment_created_at") else path[-1], left[0][2].split(":")[0])
                        outs.add(key)
                        self.assertEqual(left[0][2].split(":")[1], name)
                        again = [str(uuid.uuid4()), stamp(now + dt.timedelta(milliseconds=5))]
                        self.assertEqual(self.rest(step, facts, self.shows(step, name, again, since), "PASS"), [])
        self.assertGreater(n, 250)
        older, changed = "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST", "DEPLOYMENT_CREATED_AT_CHANGED"
        self.assertEqual(outs, {("baseline", "id", older), ("baseline", "time", changed), (REPOINT, "deployment_id", older), (REPOINT, "time", changed),
                                     ("closed-configuration", "id", older), ("closed-configuration", "time", changed),
                                     ("routing", "deployment_id", older), ("routing", "time", changed)})

    def facts_of(self, step, kind, ev, run, now):
        try:
            with rs.before_the_merge():
                return sr.verify_facts(kind, copy.deepcopy(ev), run.d, self.frozen, step=step, ctx=run, now=now)[1] or {}
        except sr.Refused:
            return None

    def looked_again(self, s, k, ev, **change):
        """The way out of a wrong digest in the begin file: one more capture of the four rows, in the close file."""
        if (s, k) == (REPOINT, "repoint"):
            ev["images_again"] = {"captured_at": stamp(when(ev["captured_at"]) + dt.timedelta(milliseconds=1)), "services": {
                n: {**r, "image_sha256": ev["services"][n]["image_after_sha256"]} for n, r in self.at(REPOINT, "images_before")[0]["services"].items()}}
        return ev


class AnotherLook(Slips):
    """images_again: what it must be, and what the record says."""
    test_the_list_of_begin_files_is_complete = test_the_honest_files_finish = test_after_one_slip_the_right_files_finish = None
    test_a_wrong_time_of_a_deployment_the_run_had_not_seen = test_after_one_slip_in_a_close_file_the_right_files_finish = None

    def close(self, slip, change=lambda ev: None, again=True):
        """(refusal or None, note, facts, the refusal's lines) of the close after a begin whose digests were changed by `slip`."""
        ev = self.at(REPOINT, "images_before")[0]
        slip(ev["services"])
        facts = self.accepted(REPOINT, "images_before", ev)
        close, run, now = self.at(REPOINT, "repoint")
        run.chain = sr.Chain([{**r, "facts": {**(r["facts"] or {}), **facts}} if (r["step"], r["status"]) == (REPOINT, "UNKNOWN") else r for r in run.chain], "0" * 64, False)
        if again:
            close = self.looked_again(REPOINT, "repoint", close)
        change(close)
        try:
            return None, *sr.verify_facts("repoint", close, run.d, self.frozen, step=REPOINT, ctx=run, now=now), ()
        except sr.Refused as e:
            return str(e), None, None, getattr(e, "more", ())

    def one(self, services):
        services["ledger"]["image_sha256"] = "9" * 64

    def swapped(self, services):
        a, b = services["ledger"], services["detection"]
        a["image_sha256"], b["image_sha256"] = b["image_sha256"], a["image_sha256"]

    def test_both_digests_are_shown_and_recorded(self):
        right = {n: r["image_after_sha256"] for n, r in self.at(REPOINT, "repoint")[0]["services"].items()}
        began = self.at(REPOINT, "images_before")[0]["services"]
        for slip, names in ((self.one, ["ledger"]), (self.swapped, ["detection", "ledger"])):
            code, _, _, more = self.close(slip, again=False)
            self.assertEqual(code, "REPOINT_IMAGE_DISAGREES:" + ",".join(names))
            said = {m["service"]: (m["digest_in_the_begin_file"], m["digest_in_the_close_file"]) for m in more if "service" in m}
            code, note, facts, _ = self.close(slip)
            self.assertIsNone(code)
            self.assertEqual(facts["images"], right)
            self.assertEqual(sorted(facts["images_before_wrong"]), names)
            for n in names:
                wrong = facts["images_before_wrong"][n]
                self.assertEqual(said[n], (wrong, right[n]))
                self.assertIn("the begin file was wrong for %s: it gave %s, the close file and a later capture of the same deployment (%s) give %s" % (n, wrong, began[n]["deployment_id"], right[n]), note)

    def test_what_is_no_third_look(self):
        def again(f):
            return lambda ev: f(ev["images_again"], ev)
        other = str(uuid.uuid4())
        for name, change, want in (
                ("it agrees with the begin file", again(lambda a, ev: a["services"]["ledger"].update(image_sha256="9" * 64)), "IMAGES_AGAIN_DISAGREES:ledger"),
                ("another service differs", again(lambda a, ev: a["services"]["detection"].update(image_sha256="8" * 64)), "IMAGES_AGAIN_DISAGREES:detection"),
                ("another deployment", again(lambda a, ev: a["services"]["ledger"].update(deployment_id=other)), "IMAGES_AGAIN_OTHER_DEPLOYMENT:ledger"),
                ("another creation time", again(lambda a, ev: a["services"]["ledger"].update(deployment_created_at="2026-12-01T00:00:00Z")), "IMAGES_AGAIN_OTHER_DEPLOYMENT:ledger"),
                ("taken with the close file", again(lambda a, ev: a.update(captured_at=ev["captured_at"])), "IMAGES_AGAIN_NOT_AFTER_THE_CLOSE_FILE"),
                ("taken before the begin", again(lambda a, ev: a.update(captured_at="2026-12-01T00:00:00Z")), "IMAGES_AGAIN_NOT_FRESH"),
                ("no time", again(lambda a, ev: a.update(captured_at=None)), "IMAGES_AGAIN_CAPTURED_AT_INVALID"),
                ("three rows", again(lambda a, ev: a["services"].pop("ledger")), "IMAGES_BEFORE_SERVICE_SET"),
                ("another commit", again(lambda a, ev: a["services"]["ledger"].update(deployment_commit="0" * 40)), "IMAGES_BEFORE_COMMIT:ledger"),
                ("a key more", again(lambda a, ev: a.update(x=1)), "IMAGES_BEFORE_SCHEMA")):
            with self.subTest(name):
                self.assertEqual(self.close(self.one, change)[0], want)

    def test_with_and_without_a_new_deployment_after_the_repoint(self):
        """The commit of the repoint can start a deployment: another id, the image as it was. An image that changed refuses as ever."""
        began = self.at(REPOINT, "images_before")[0]["services"]
        for same in (False, True):
            def runs(ev, same=same):
                r = ev["services"]["ledger"]
                r.update({k: began["ledger"][k] for k in ("deployment_id", "deployment_created_at")} if same else {
                    "deployment_id": str(uuid.uuid4()), "deployment_created_at": ev["captured_at"]})
            self.assertIsNone(self.close(self.one, runs)[0])

            def changed(ev, runs=runs):
                runs(ev)
                ev["services"]["ledger"]["image_after_sha256"] = "9" * 64
            self.assertEqual(self.close(self.one, changed)[0], "REPOINT_IMAGE_CHANGED:ledger")

    def test_a_begin_record_without_these_facts_refuses_by_name(self):
        """No begin of this runner writes such a record; it is refused, and never an exception."""
        close, run, now = self.at(REPOINT, "repoint")
        for change in (lambda f: f.pop("ids"), lambda f: f.update(ids=None), lambda f: f.update(ids={}), lambda f: f["ids"]["deployment"].pop("ledger"),
                       lambda f: f.pop("images_before"), lambda f: f["images_before"].pop("ledger")):
            chain = copy.deepcopy(run.chain[:])
            change(next(r["facts"] for r in chain if (r["step"], r["status"]) == (REPOINT, "UNKNOWN")))
            broken = copy.copy(run)
            broken.chain = sr.Chain(chain, "0" * 64, False)
            self.assertEqual(self.verify(REPOINT, "repoint", close, broken, now), "IMAGES_BEFORE_NOT_RECORDED")

    def test_a_third_look_that_was_not_asked_for_is_checked_too(self):
        self.assertIsNone(self.close(lambda s: None)[0])
        self.assertEqual(self.close(lambda s: None, lambda ev: ev["images_again"]["services"]["ledger"].update(image_sha256="8" * 64))[0], "IMAGES_AGAIN_DISAGREES:ledger")

    def test_the_file_of_the_begin_is_no_third_look(self):
        """Its bytes are used evidence of this very step; the third look is claimed like every other evidence."""
        ev = self.looked_again(REPOINT, "repoint", self.at(REPOINT, "repoint")[0])
        self.assertEqual(sr.nested_exports("repoint", ev), [sr.evidence_identity(ev["images_again"])])


if __name__ == "__main__":
    unittest.main()
