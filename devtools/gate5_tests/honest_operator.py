"""Round 22, rule 52: an operator who tells the truth, and a production that keeps its state, for whole sittings by the runner's own commands.

Production  what Railway holds and shows, on the state of the runner's own rehearsal (sitting_runner.Rehearsal), and the only place here that makes evidence: a new
            required field of a file is a field of the rehearsal's, or one line in `file_of_begin` or `file_of_close`.
Operator    gives the commands, reads production again when a file is refused, deploys once more what a refusal names, and waits. Mixed into a TestCase that has
            the fixtures (a run directory, a key store, a frozen plan): test_gate5_runner2_round22b_operator.
events      what real life does to one sitting, drawn from a seed before it starts, so that no answer of the runner changes what happens.

As a tool, for many seeds: python3 devtools/gate5_tests/honest_operator.py FIRST LAST. Offline, synthetic data only."""
import collections
import contextlib
import copy
import datetime as dt
import io
import json
import random
import re
import sys
import types
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402

UTC = dt.timezone.utc
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
REPOINT, WRITER, CRASH = "production-branch-repoint", "secret-provision", "crash-notification"
CLOSED_BY_BEGIN = ("decisions", WRITER)  # their begin ends with their PASS
BLOCKERS = sr.open_blockers  # the real one: the fixtures replace it
A_MORNING = dt.datetime(2026, 12, 28, 17, 0, tzinfo=UTC)  # a Monday, 9:00 in Los Angeles
# Instants the Mac's own clock wrote. Every other one is Railway's.
OF_THE_MAC = re.compile(r"(?:\w+_)?captured_at|committed_at|measured_at")


def moved(instant, seconds):
    return sr.stamp(dt.datetime.fromisoformat(instant.replace("Z", "+00:00")) + dt.timedelta(seconds=seconds))


def by_the_macs_clock(x, seconds):
    """A file as the operator writes it when his clock is that many seconds ahead."""
    if type(x) is dict:
        return {k: moved(v, seconds) if type(v) is str and OF_THE_MAC.fullmatch(k) else by_the_macs_clock(v, seconds) for k, v in x.items()}
    return [by_the_macs_clock(v, seconds) for v in x] if type(x) is list else x


class Production:
    def __init__(self, frozen, baseline, at):
        self.at, self.shown, self.ran = at, None, {}
        self.rehearsal = sr.Rehearsal(frozen, sr.RehearsedRun(frozen), at)
        for s in baseline["services"]:  # what runs today; nothing for a service that was never deployed
            self.services[s["service"]["name"]]["latestDeployment"] = copy.deepcopy(s["latestDeployment"])
        self.committed, self.crash, self.pages = {}, None, {}
        self.look()

    @property
    def services(self):
        return self.rehearsal.state["services"]

    def running(self, names):
        return {n: dict(self.services[n]["latestDeployment"]) for n in names}

    def look(self):
        """The page of every deployment there ever was: id -> service."""
        self.pages.update({e["latestDeployment"]["id"]: n for n, e in self.services.items() if e["latestDeployment"]})

    def wait(self, **time):
        self.at += dt.timedelta(**time)

    def deploy(self, *names):
        """A person, or Railway by itself, deploys what is configured now once more."""
        self.wait(seconds=20)
        self.rehearsal.now = self.at
        self.rehearsal.redeploy([n for n in names if self.services[n]["source"]])
        self.wait(seconds=20)
        self.look()

    # ---- the files
    @contextlib.contextmanager
    def making(self, chain):
        """The rehearsal's clock is production's, and it knows the records of the real run."""
        self.wait(minutes=2)
        self.rehearsal.run.chain, self.rehearsal.now = sr.Chain(list(chain), "0" * 64, False), self.at
        yield self.rehearsal
        self.at = max(self.at, self.rehearsal.now) + dt.timedelta(seconds=1)
        self.look()

    def file_of_begin(self, step, chain):
        """[(option, file)]."""
        with self.making(chain) as r:
            evidence, export = r.begin_evidence(step)
        if step == REPOINT:
            self.ran = self.running(FOUR)  # what the file shows: whatever is deployed later did not run "before" (round 23, N27)
        return [(o, x) for o, x in (("--evidence", evidence), ("--production-export", export)) if x is not None]

    def file_of_close(self, step, chain, again=False):
        """The step's actions, then its file. again: the actions were done, production is only read once more."""
        with self.making(chain) as r, patch.object(r, "redeploy", lambda names: None) if again else contextlib.nullcontext():
            ev = r.close_evidence(step)
        if type(ev) is not dict:
            return ev
        if "committed_at" in ev:
            ev["committed_at"] = self.committed.setdefault(step, ev["committed_at"])
        if step == CRASH:  # it happened once
            once = {k: ev[k] for k in ("deployment_id", "deployment_created_at", "crashed_at")}
            self.crash = self.crash if again else once
            ev.update(self.crash)
        if step == REPOINT:
            for n, row in ev["services"].items():
                row["before"].update(deployment_id=self.ran[n]["id"], deployment_created_at=self.ran[n]["at"], image_sha256=self.digest(n))
        if step == "schedule-activation":  # read, then deployed: a second time only the newest deployment is read, while the first readback is young enough; else both once more
            if again and self.at - dt.datetime.fromisoformat(self.switched["captured_at"].replace("Z", "+00:00")) < dt.timedelta(minutes=20):
                ev["captured_at"] = self.switched["captured_at"]
            elif again:
                return self.file_of_close(step, chain)
            self.switched = copy.deepcopy(ev)
        if step == "merge":
            ev["main_merge_commit"] = rs.merge_fixture()[3]
        return ev

    def export(self, chain):
        with self.making(chain) as r:
            return r.export()

    @staticmethod
    def digest(service):
        """The image a repo-sourced service runs, as the rehearsal builds it."""
        return sr.sha(service.encode())

    def binding(self, inventory):
        return self.rehearsal.binding(inventory)

    def write(self, binding):
        """The writer's work: its state file."""
        self.rehearsal.run.d = sr.RehearsedDirectory()
        self.rehearsal.write_secrets(binding)
        return self.rehearsal.run.d.writer_state


class Operator:
    """Mixed into a TestCase with the fixtures of the suite (root, run, plan, baseline, frozen, ks, ev)."""

    def start(self, freeze, at=A_MORNING, clock_ahead=0):
        """freeze(raw export) -> frozen plan."""
        me, real = self, dt.datetime
        self.clock_ahead, self.merged, self.mistypes, self.locked, self.log = clock_ahead, False, False, False, []
        self.production = types.SimpleNamespace(at=at)

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                me.production.at += dt.timedelta(milliseconds=1)
                t = me.production.at + dt.timedelta(seconds=me.clock_ahead)
                t = real(t.year, t.month, t.day, t.hour, t.minute, t.second, t.microsecond, UTC)
                return t.astimezone(tz) if tz else t.replace(tzinfo=None)
        get_key = self.ks.get_key

        def key(run_id):
            if self.locked:
                raise sr.Refused("KEYSTORE_READ_FAILED")
            return get_key(run_id)
        for p in (patch.object(dt, "datetime", Clock), patch.object(sr, "TRIGGER_HAS_ENDED", rs.TRIGGER_HAS_ENDED), patch.object(sr, "first_due_for", rs.FIRST_DUE_FOR), patch.object(sr, "open_blockers", BLOCKERS), patch.object(sr, "confirm", self.types_the_phrase),
                  patch.object(sr, "ask", self.looks_it_up), patch.object(sr, "run_writer_process", self.runs_the_writer), patch.object(self.ks, "get_key", key)):
            self.enterContext(p)
        self.baseline["captured_at"] = sr.stamp(at)
        self.frozen = freeze(json.dumps(self.baseline))
        self.plan.write_text(json.dumps(self.frozen))
        self.production = Production(self.frozen, self.baseline, at)

    # ---- at the keyboard
    def types_the_phrase(self, phrase):
        if self.mistypes:
            no = sr.Refused("NOT_APPROVED")
            no.mistyped = True  # as confirm marks it: the right words, not exactly
            raise no

    def looks_it_up(self, prompt):
        """The last 12 characters of the digest of the deployment the screen names: from its page on Railway, not from a file."""
        page = next((i for i in self.production.pages if i in prompt), None)
        return self.production.digest(self.production.pages[page])[-12:] if page else ""

    def runs_the_writer(self, args, timeout, on_ready=None):
        state = self.production.write(Path(args[args.index("--binding") + 1]).read_bytes())
        on_ready(len(json.loads(state)["completed_names"]))
        self.production.wait(minutes=5)
        (Path(args[args.index("--state") + 1])).write_bytes(state)
        return types.SimpleNamespace(returncode=0)

    # ---- the commands
    def command(self, *argv, run=None, plan=None):
        """The refusal of one command, or None. What it printed: self.screen; the lines of its refusal: self.told."""
        sr._reset_snapshot()  # each command is a process of its own
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.nullcontext() if self.merged else rs.before_the_merge():
            try:
                sr.main([*argv, "--run", str(run or self.run), "--plan", str(plan or self.plan)])
                return None
            except sr.Refused as e:
                self.told = e.more
                return str(e)
            finally:
                self.screen = out.getvalue()

    def chain(self, run=None):
        d = run or self.run
        return sr.load_chain(d, *sr.load_manifest(d)) if (d / "manifest.json").exists() else []

    def state(self, run=None):
        """(records, stopped) as the status command and the files say it."""
        sr._reset_snapshot()
        d = run or self.run
        return len(list(d.glob("rec-*.json"))), sr.status(d)["stopped"]

    def files(self, step):
        return [(o, by_the_macs_clock(x, self.clock_ahead)) for o, x in self.production.file_of_begin(step, self.chain())]

    def close_file(self, step, again=False):
        self.merged = self.merged or step == "merge"
        ev = by_the_macs_clock(self.production.file_of_close(step, self.chain(), again), self.clock_ahead)
        self.read_then, self.watched_then = self.log_read(ev), self.log_read(ev, "observer")
        return ev

    @staticmethod
    def log_read(ev, name="coordinator"):
        """When the log of the coordinator (or the observer) was read, by the file."""
        logs = ev.get("supervisor_logs") if type(ev) is dict else None
        row = logs.get(name) if type(logs) is dict else None
        return row.get("captured_at") if type(row) is dict else None

    def given(self, x):
        """A file's path: x is a path already, or what the file holds."""
        return x if type(x) is str else self.ev(x)

    def begin(self, step, files, **where):
        more = []
        if step == WRITER:
            b = self.root / "binding.json"
            b.write_bytes(self.production.binding(files[0][1]) if files and type(files[0][1]) is dict else b"{}")
            more = ["--binding", str(b)]
        no = self.command("begin", step, *[a for o, x in files for a in (o, self.given(x))], *more, **where)
        return no

    def close_export(self):
        """Round 30: production as it is now, by the same command as every other export."""
        with contextlib.suppress(sr.Refused):  # Railway answers also while the key store of the Mac does not
            self.chain_read = self.chain()
        p, at = self.production, self.production.at
        export = {**p.export(self.chain_read), "captured_at": sr.stamp(at + dt.timedelta(milliseconds=5))}
        p.at = at + dt.timedelta(milliseconds=10)  # one command: it takes no time worth telling
        return by_the_macs_clock(export, self.clock_ahead)

    def close(self, step, ev, result="PASS", export=None, **where):
        """export: another one than production shows now."""
        more = []
        if ev is not None and result == "PASS" and step in rs.TWO_FILES:
            export = self.close_export() if export is None else export
            if type(export) is dict and self.log_read(ev) is not None and self.log_read(ev) == getattr(self, "read_then", None):  # as the step says: the export, and then that log; a test that gives its own time keeps it
                ev = copy.deepcopy(ev)
                for n in ("observer", "coordinator") if step == "schedule-activation" else ("coordinator",):
                    if self.log_read(ev, n) == (self.read_then if n == "coordinator" else getattr(self, "watched_then", None)) is not None:
                        ev["supervisor_logs"][n]["captured_at"] = max(self.read_then, moved(export["captured_at"], 0.001), key=sr.canonical_instant)
            more = ["--production-export", self.given(export)]
        return self.command("close", step, "--result", result, *(["--evidence", self.given(ev)] if ev is not None else []), *more, **where)

    # ---- what he does about a refusal
    def until_it_passes(self, step, first, read_again, send, patience=4):
        """None, or the refusal nothing helped against (the same one came `patience` times). Look again; deploy once more what the refusal names; wait."""
        ev, came = first, collections.Counter()
        while True:
            no = send(ev)
            if no is None:
                return None
            came[no] += 1
            turn = sum(came.values()) - 1
            if came[no] == patience:
                return no
            self.log.append((step, no))
            if self.state()[1] is not False:
                return no + " | STOPPED"
            named = [n for n in sorted(self.production.services) if re.search(r"(?<![a-z-])%s(?![a-z-])" % re.escape(n), no)]
            if turn and re.match("NOT_DEPLOYED|DEPLOYMENT_NOT_AFTER|DEPLOYMENT_OLDER|SERVICE_NOT_RUNNING", no):
                self.production.deploy(*named)
            elif turn and no == "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK":
                self.production.deploy("backup-trigger")
            elif turn:
                self.production.wait(minutes=3)
            ev = read_again()


# ================================================================== real life
KINDS = ("Railway deploys between the file and the command", "Railway deploys between the begin and the commit", "Railway deploys between two files",
         "a service is down in one export", "the keychain is locked", "a break of two hours", "he types a phrase wrongly", "the Mac's clock is ahead", "the Mac's clock is behind")

WITH_AN_EXPORT = ("closed-configuration", WRITER, "secret-commit", "compliance-commission")  # the begins that take one


def events(seed, steps):
    """{"clock_ahead": seconds, "at": instant, step: [kinds]}: about one step in three has something."""
    rng = random.Random(seed)
    ahead = rng.choice((-55, -8, 8, 55))
    out = {"clock_ahead": ahead, "at": A_MORNING + dt.timedelta(days=rng.randrange(3), minutes=rng.randrange(60))}
    for step in steps:
        can = [k for k in KINDS[:5] + KINDS[6:7] if (k != KINDS[3] or step in WITH_AN_EXPORT) and (k not in KINDS[1:3] or step not in CLOSED_BY_BEGIN)]
        out[step] = [rng.choice(can)] if rng.random() < 0.35 else []
    out[rng.choice(steps[steps.index("merge") + 1:steps.index("control-activation")])].append(KINDS[5])
    return out


def down(files, rng):
    """The same files, with one service down in the export among them."""
    files = copy.deepcopy(files)
    export = next(x for _, x in files if "environment" in x)
    s = rng.choice([s for s in export["services"] if s["latestDeployment"]])
    s["latestDeployment"]["status"] = rng.choice(("DEPLOYING", "CRASHED"))
    return files


def live(op, steps, life, seed):
    """One sitting under these events. None, or (step, refusal) where an honest operator cannot go on."""
    rng, p = random.Random(seed + 1), op.production
    anybody = lambda: rng.sample([n for n in sorted(p.services) if p.services[n]["source"] and p.services[n]["latestDeployment"]], 2)  # noqa: E731
    op.happened = {KINDS[7] if life["clock_ahead"] > 0 else KINDS[8]}
    assert op.command("init") is None
    for step in steps:
        has = life[step]
        op.happened.update(has)
        if KINDS[5] in has:
            p.wait(hours=2)
        files = op.files(step)
        if KINDS[0] in has:
            p.deploy(*anybody())
        if KINDS[3] in has:
            files = down(files, rng)
        for kind, name in ((KINDS[4], "locked"), (KINDS[6], "mistypes")):
            if kind in has:
                setattr(op, name, True)
                op.begin(step, files)  # refused where a phrase is asked or a key is needed
                setattr(op, name, False)
        if step not in {r["step"] for r in op.chain()}:
            no = op.until_it_passes(step, files, lambda s=step: op.files(s), lambda f, s=step: op.begin(s, f))
            if no:
                return step, no
        if step in CLOSED_BY_BEGIN:
            continue
        if KINDS[1] in has:
            p.deploy(*anybody())
        ev = op.close_file(step)
        if KINDS[2] in has:
            p.deploy(*anybody())
            ev = op.close_file(step, again=True)
        no = op.until_it_passes(step, ev, lambda s=step: op.close_file(s, again=True), lambda f, s=step: op.close(s, f))
        if no:
            return step, no
    return None


if __name__ == "__main__":
    import test_gate5_runner2_round22b_operator as o22  # the fixtures
    first, last = int(sys.argv[1]), int(sys.argv[2])
    bad = 0
    for n in range(first, last):
        got = o22.a_life(n)
        if got[0] is not None:
            bad += 1
            print(n, *got, flush=True)
    print("sittings %d, dead ends %d" % (last - first, bad))
