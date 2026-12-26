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
               ("secret-commit", "writer_export"), ("compliance-commission", "commission_guard"),
               ("compliance-commission", "commission_export")}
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
        out, on, beside = [], False, {}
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
            given = change(s, k, copy.deepcopy(ev))
            if k == "close_export" and s in beside:  # round 30: it is compared with the file beside it
                run.rows = beside[s]
            elif s in rs.TWO_FILES and (s, k) not in BEGIN_FILES and type(given) is dict:
                beside[s] = [(n, i, at) for role, n, i, at in sr.shown_ids(k, given) if role == "deployment"]
            r = self.verify(s, k, given, run, now)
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
        n, open_ = 0, 0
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
                    with self.subTest(step=step, kind=kind, path=path, wrong=str(wrong)[:40]):
                        self.assertEqual(self.rest(step, facts), [])
        self.assertGreater(n, 400)
        self.assertGreater(open_, 20)
        # round 21: nothing a begin file says wrongly stops a later right file (the time of a deployment only a new one: the next test)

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
        self.assertEqual(n, 5)  # (round 30: also in the exports of the closes) where the slipped time is met again before that service is deployed anyway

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
                    self.assertNotIn(path, (("committed_at",), ("captured_at",)))  # round 28: also at schedule-activation the close itself sees the deployment (trigger_runs)
                    row = got(good, path[:-1])
                    exported = "latestDeployment" in path
                    name = got(good, path[:-2])["service"]["name"] if exported else "backup-trigger" if path[0] == "trigger_runs" else path[1]
                    since = ["", row["id"], row["at"]] if exported else ["", row["deployment_id"], row["deployment_created_at"]]
                    with self.subTest(step=step, path=path, wrong=str(wrong)[:40]):
                        key = (step, "time" if path[-1] in ("at", "deployment_created_at") else path[-1], left[0][2].split(":")[0])
                        outs.add(key)
                        self.assertEqual(left[0][2].split(":")[1], name)
                        again = [str(uuid.uuid4()), stamp(now + dt.timedelta(milliseconds=5))]
                        self.assertEqual(self.rest(step, facts, self.shows(step, name, again, since), "PASS"), [])
        self.assertGreater(n, 250)
        older, changed = "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST", "DEPLOYMENT_CREATED_AT_CHANGED"
        self.assertEqual(outs, {("baseline", "id", older), ("baseline", "time", changed),
                                     # round 30: a slip in a typed id or time of the repoint, secret-commit, routing or schedule-activation is seen at once, by the export beside it. One in that export itself:
                                     ("secret-commit", "id", older), ("secret-commit", "time", changed), ("owner-limits", "id", older), ("owner-limits", "time", changed), ("owner-activation:finance", "id", older),
                                     ("owner-activation:finance", "time", changed),
                                     ("closed-configuration", "id", older), ("closed-configuration", "time", changed)})

    def production_beside(self, export, rows):
        """Production as the export shows it: what a wrong file says changes nothing there."""
        return export

    def facts_of(self, step, kind, ev, run, now):
        try:
            with rs.before_the_merge():
                facts = sr.verify_facts(kind, copy.deepcopy(ev), run.d, self.frozen, step=step, ctx=run, now=now)[1] or {}
                if step in rs.TWO_FILES and kind != "close_export":  # round 30: and the export beside it, as it is on production
                    _, _, export, run, now = next(x for x in self.seen if x[:2] == (step, "close_export"))
                    run = copy.copy(run)
                    run.rows = [(n, i, at) for role, n, i, at in sr.shown_ids(kind, ev) if role == "deployment"]
                    sr.verify_facts("close_export", self.production_beside(copy.deepcopy(export), run.rows), run.d, self.frozen, step=step, ctx=run, now=now)
                return facts
        except sr.Refused:
            return None


if __name__ == "__main__":
    unittest.main()
