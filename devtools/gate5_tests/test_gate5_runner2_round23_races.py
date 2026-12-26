"""Round 23: what was only in the attackers' scripts. (1) Real processes that work on ONE run at the same time (begin against begin, stop against begin, close against stop, all of them
together), and two runs that claim the same evidence in one registry. In the ordered races one process is held at a named point until the other has ended; the free ones start at one
barrier, and only what must hold in every order is asked. (2) What a registry with many claims costs, counted in reads and key-store calls. Synthetic data only.
Beside this file: two runs that close with evidence of their own (round21_looks.TwoProcesses); two runs at a one-time step (round22b_latch)."""
import contextlib
import io
import json
import multiprocessing
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402

refused = r18.refused
STEP = "backup-proof"
PRIOR = landed.STEPS[:landed.STEPS.index(STEP)]
FORK = multiprocessing.get_context("fork")
LOCKED, NO_RETRY = "RUN_LOCKED", "STEP_ALREADY_BEGUN_NO_RETRY"


class Processes(r18.Base):
    def setUp(self):
        super().setUp()
        self.ks = rs.FileKeyStore(self.root / "ks")
        for p in (patch.object(sr, "KEYSTORE", self.ks), patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "ONE_TIME_STEPS", ()), patch.object(rs, "own_latches", lambda *a: None),
                  patch.object(sr, "confirm", lambda phrase: None), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.2)):
            self.enterContext(p)
        self.runs = {}

    def made(self, name, begun):
        """A run with everything before the step behind it; begun: the step too. And all files as they are now."""
        self.new_run(*PRIOR, begun=STEP if begun else None)
        self.runs[name] = (self.run, self.ev(rs.att(STEP)))
        places = [*(run for run, _ in self.runs.values()), self.ks.d, self.root / sr.REGISTRY_NAME, self.root / sr.STOP_MARKERS]
        self.kept = {p: {f.name: f.read_bytes() for f in p.iterdir()} if p.exists() else {} for p in places}

    def put_back(self):
        for p, files in self.kept.items():
            for f in p.iterdir() if p.exists() else ():
                if f.name not in files or f.read_bytes() != files[f.name]:
                    f.unlink()
            for n, data in files.items():
                if not (p / n).exists():
                    (p / n).write_bytes(data)
                    (p / n).chmod(0o600)

    def argv(self, what, name="one"):
        run, ev = self.runs[name]
        return {"begin": ["begin", STEP], "close": ["close", STEP, "--result", "PASS", "--evidence", ev], "stop": ["stop"], "status": ["status"]}[what], run

    def command(self, what, name="one"):
        """One command as its process ends: its exit status, or the refusal."""
        argv, run = self.argv(what, name)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                return sr.main([*argv, "--run", str(run)]) if what in ("stop", "status") else self.call(*argv, run=run)
            except sr.Refused as e:
                return str(e)

    def together(self, jobs):
        """Each job in a process of its own; every one has to come to an end."""
        answers, ps = FORK.SimpleQueue(), []
        for i, job in enumerate(jobs):
            ps.append(FORK.Process(target=lambda i=i, job=job: answers.put((i, job()))))
            ps[-1].start()
        for p in ps:
            p.join(180)
        self.assertEqual([p.exitcode for p in ps], [0] * len(ps))
        got = dict(answers.get() for _ in ps)
        return [got[i] for i in range(len(ps))]

    def held(self, first, point, second, names=("one", "one")):
        """`first` waits at `point` (a call of its key store, told by its last argument) until `second` has ended. (what each says)"""
        inside, over = FORK.Event(), FORK.Event()
        call, is_it = point

        def one():
            real = getattr(self.ks, call)

            def wait(*a):
                if is_it(a[-1]) and not inside.is_set():
                    inside.set()
                    self.assertTrue(over.wait(120))
                return real(*a)
            setattr(self.ks, call, wait)
            try:
                return self.command(first, names[0])
            finally:
                inside.set()

        def two():
            self.assertTrue(inside.wait(120))
            try:
                return self.command(second, names[1])
            finally:
                over.set()
        return self.together([one, two])

    def records(self, name="one"):
        return [(r["step"], r["status"]) for r in (json.loads(f.read_text()) for f in sorted(self.runs[name][0].glob("rec-*.json"))) if (r["step"], r["status"]) not in self.before]

    @property
    def before(self):
        return {(s, x) for s in PRIOR for x in ("UNKNOWN", "PASS")}

    def look(self, name="one"):
        st = sr.status(self.runs[name][0])
        return st["stopped"], st["chain"]


HEAD = lambda word: ("set_head", lambda h: h.endswith(":" + word))  # noqa: E731


class OneRun(Processes):
    def test_begin_against_begin(self):
        self.made("one", False)
        self.assertEqual(self.held("begin", HEAD("UNKNOWN"), "begin"), [0, LOCKED])
        self.assertEqual((self.records(), self.look()), ([(STEP, "UNKNOWN")], (False, "VALID")))
        self.assertEqual(self.command("begin"), NO_RETRY)

    def test_stop_against_begin(self):
        """The begin has announced its record: the stop is put beside it, and the begin ends the run instead of going on."""
        self.made("one", False)
        begin, stop = self.held("begin", HEAD("UNKNOWN"), "stop")
        self.assertEqual(stop, 3)
        self.assertRegex(str(begin), "STOP")
        self.assertIs(self.look()[0], True)
        self.assertNotIn((STEP, "PASS"), self.records())
        self.command("stop")
        self.assertEqual(self.look(), (True, "VALID"))
        self.assertRegex(str(self.command("begin")), "STOPPED")
        self.put_back()
        stop, begin = self.held("stop", ("set_stop", lambda a: True), "begin")  # the other way round: the stop has the run
        self.assertEqual((stop, begin), (0, LOCKED))
        self.assertEqual((self.look(), (STEP, "UNKNOWN") in self.records()), ((True, "VALID"), False))

    def test_close_against_stop(self):
        self.made("one", True)
        close, stop = self.held("close", HEAD("PASS"), "stop")
        self.assertEqual(stop, 3)
        self.assertRegex(str(close), "STOP")
        self.assertEqual((self.look()[0], self.status_of(STEP, run=self.runs["one"][0])), (True, "FAIL"))
        self.put_back()
        stop, close = self.held("stop", ("set_stop", lambda a: True), "close")
        self.assertEqual((stop, close), (0, LOCKED))
        self.assertEqual((self.look(), self.records()[-1]), ((True, "VALID"), (STEP, "FAIL")))
        self.assertIsInstance(self.command("close"), str)

    def test_all_at_once(self):
        """Released by one barrier. In every order: one begin at most, one PASS at most and only if it was said, a stop that was said is one, and nothing is left half done."""
        self.enterContext(patch.object(rs, "ALONE", [False]))
        seen = set()
        for begun, crowd in ((False, ("begin",) * 4 + ("status",) * 2), (True, ("close",) * 4 + ("status",) * 2), (False, ("begin", "begin", "stop", "stop", "status")),
                             (True, ("close", "close", "stop", "stop", "status"))):
            if self.runs:  # no claim of the last crowd stays
                self.put_back()
                self.runs.clear()
            self.made("one", begun)
            for _ in range(6):
                self.put_back()
                start = FORK.Barrier(len(crowd))

                def job(what, start=start):
                    start.wait(120)
                    return self.command(what)
                got = self.together([lambda what=what: job(what) for what in crowd])
                said = {w: [g for w2, g in zip(crowd, got, strict=True) if w2 == w] for w in set(crowd)}
                note = (begun, said)
                stopped, chain = self.look()
                records = self.records()
                for w in ("begin", "close"):
                    self.assertLessEqual(said.get(w, []).count(0), 1, note)
                self.assertLessEqual(records.count((STEP, "UNKNOWN")), 1, note)
                self.assertLessEqual(records.count((STEP, "PASS")), 1, note)
                self.assertGreaterEqual(records.count((STEP, "PASS")), said.get("close", []).count(0), note)
                self.assertEqual(stopped, "stop" in crowd and any(g in (0, 3) for g in said["stop"]), note)
                if "stop" not in crowd:
                    main = "close" if begun else "begin"
                    if 0 not in said[main]:  # on a busy machine two looks can hold the run for longer than all of them wait: then nobody did anything, and the command alone does it
                        self.assertEqual((set(said[main]), records.count((STEP, "PASS" if begun else "UNKNOWN"))), ({"RUN_LOCKED"}, 0), note)
                        said[main].append(self.command(main))
                    self.assertEqual((said[main].count(0), chain, stopped), (1, "VALID", False), note)
                else:
                    self.command("stop")
                    self.assertEqual(self.look(), (True, "VALID"), note)
                    self.assertNotIn("UNKNOWN", {x["status"] for x in sr.status(self.runs["one"][0])["steps"]}, note)
                seen.add((begun, "stop" in crowd))
        self.assertEqual(len(seen), 4)


class OneRegistry(Processes):
    def test_two_runs_with_the_same_evidence(self):
        """The first is held after its claim, before its record; then both at once, six times: the evidence belongs to one run."""
        self.made("one", True)
        self.made("two", True)
        self.runs["two"] = (self.runs["two"][0], self.runs["one"][1])
        first, second = self.held("close", HEAD("PASS"), "close", ("one", "two"))
        self.assertEqual(first, 0)
        self.assertIn(second, ("EVIDENCE_REGISTRY_BUSY", "EVIDENCE_ALREADY_USED"))
        self.assertEqual(self.command("close", "two"), "EVIDENCE_ALREADY_USED")
        self.assertEqual([self.look(n) for n in ("one", "two")], [(False, "VALID")] * 2)
        for _ in range(6):
            self.put_back()
            start = FORK.Barrier(2)

            def job(name, start=start):
                start.wait(120)
                return self.command("close", name)
            got = self.together([lambda name=name: job(name) for name in ("one", "two")])
            self.assertEqual(got.count(0), 1, got)
            self.assertEqual([(STEP, "PASS") in self.records(n) for n in ("one", "two")], [g == 0 for g in got])
            with sr.RegistryLock():
                markers, total, _, anchored = sr.registry_state(self.ks, heal=False)
            self.assertEqual((len(markers), total, anchored), (1, 1, 1))


class RedeployedWhileAsked(claim.Commands):
    """rt-splitsecond r3: the file of the repoint's close was true when it was written; while its last question stands, Railway deploys the Ledger again. The close passes on its file: it
    cannot know. The next readback, at merge, shows the new deployment, and there it is judged. (A deployment before BEGIN is typed: round23b_before. The file itself changed at a
    question: round22c_screen, round22c_each_rule; another image in it: round21_claim.)"""

    def test_the_merge_judges_it(self):
        for what, change, want in (("the same image", {}, None), ("another image", {"image_sha256": "7" * 64}, "READBACK_IMAGE_NOT_REPOINT_IMAGE:ledger"),
                                   ("older than the one the close saw", {"deployment_created_at": "2026-11-02T00:00:00Z"}, "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:ledger")):
            with self.subTest(what):
                self.new_run("baseline", "decisions")
                self.assertIsNone(self.begin(self.seen_at_baseline))
                new, asked = {}, self.typed

                def typed(prompt, new=new, asked=asked, change=change):
                    if '"CLOSE ' in prompt or "CLOSE " in prompt:
                        new.update({**claim.made("ledger", 0), **change})
                    return asked(prompt)
                with patch.object(sr, "ask", typed):
                    self.assertIsNone(self.finish(self.seen_at_baseline))
                self.assertTrue(new)
                now = {**self.seen_at_baseline, "ledger": {**self.seen_at_baseline["ledger"], **new}}
                if want is None:
                    self.merge(now)
                    continue
                self.assertIsNone(refused(self.call, "begin", "merge"))
                rows = {n: {"source_repo": "DarksiedCEO/zbm-zbc", "source_branch": "production", "deployment_status": "SUCCESS", **now[n], "captured_at": rs.captured_at()} for n in claim.FOUR}
                self.assertEqual(refused(self.close, "merge", claim.T.merge_evidence(rows)), want)
                self.assertEqual((self.status_of("merge"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))


class ManyClaims(r18.Base):
    """The cost of a registry that other runs have filled: each load reads each claim once, a command makes the same few loads, and the key store is not asked more often."""
    # command -> how often it reads the whole registry, and how often it asks the key store, however many claims there are
    # (two of the calls: the latches of the two one-time steps, whose claims every history has since round 23, N16)
    COST = {"status": (1, 11), "begin": (2, 12), "close PASS": (5, 21),  # round 28: the last look of every begin asks the stop latch once more; round 26: status asks who holds the two one-time steps; a record asks the stop latch before it, after it, and before the screen speaks
             "close FAIL": (2, 16), "stop": (1, 13)}

    def fill(self, n):
        with sr.RegistryLock():
            _, total, h, _ = sr.registry_state(self.ks)
            for i in range(total, n):
                e = sr.sha(b"%d" % i)
                (sr.registry_dir() / e).write_text(json.dumps({"run_id": str(uuid.UUID(int=1, version=4)), "step": "baseline", "n": i + 1, "prev": h}, sort_keys=True) + "\n")
                h = sr.registry_link(h, e)
            sr.anchor_registry(self.ks, max(n, total), h)

    def counted(self, act):
        reads, lists, asked, real, names = [0], [0], [0], os.open, os.listdir

        def opened(path, *a, **k):
            reads[0] += Path(os.fspath(path)).parent.name == sr.REGISTRY_NAME
            return real(path, *a, **k)

        def listed(path=".", *a):
            lists[0] += type(path) is not int and Path(os.fspath(path)).name == sr.REGISTRY_NAME
            return names(path, *a)
        with contextlib.ExitStack() as x:
            for n in dir(self.ks):
                if n.startswith(("get_", "set_", "create_")):
                    def call(*a, f=getattr(self.ks, n)):
                        asked[0] += 1
                        return f(*a)
                    x.enter_context(patch.object(self.ks, n, call))
            x.enter_context(patch.object(sr.os, "open", opened))
            x.enter_context(patch.object(sr.os, "listdir", listed))
            act()
        return reads[0], lists[0], asked[0]

    def test_the_cost(self):
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(patch.object(sr, "confirm", lambda phrase: None))
        commands = self.commands()
        for name, (loads, asked) in self.COST.items():
            for n in (40, 240):
                prepare, act = commands["begin" if name == "status" else name]
                prepare()
                self.fill(n)
                act = self.status if name == "status" else act
                own = 1 if name == "close PASS" else 0  # its own claim, read back once
                self.assertEqual(self.counted(act), (loads * n + own, loads, asked), (name, n))


if __name__ == "__main__":
    unittest.main()
