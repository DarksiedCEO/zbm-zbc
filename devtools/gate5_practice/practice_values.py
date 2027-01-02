#!/usr/bin/env python3
"""PRACTICE ONLY. Makes the variables of the practice project on the Mac of the person who runs it, checks them, and hands them to Railway.

  python3 -B practice_values.py make  --repo REPO --out DIR       makes DIR/values.json (folder 0700, file 0600); prints no value
  python3 -B practice_values.py check --repo REPO --out DIR       looks at it again; changes nothing
  python3 -B practice_values.py set   --repo REPO --out DIR --stage before|closed|control|store|mail|stripe --project ID --environment ID [--only SERVICE]
  python3 -B practice_values.py later --repo REPO --out DIR [--observer-volume-is-new]    moves only the date of the first backup; every other value stays
  python3 -B practice_values.py words --repo REPO --out DIR       the settings that are no variables (start command, volume, limits): no value in it
  python3 -B practice_values.py wipe  --out DIR                   takes the file away

The variables are not invented here: they are the operations of the frozen plan (phase_templates, credential_plan), applied by the same
Walk that the rehearsal real_programs.py uses, in the order of the sitting. Every token is random and made on this machine.
Three stages ask for real practice values, hidden: `store` (the key of the practice bucket), `mail` (the practice key of Resend), `stripe` (the
read-only TEST key). They go to Railway only, never into the file.
A stage may be given again, an earlier one never: it would put old or made-up values back."""
import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

PRODUCTION = "zbm-zbc"  # never a target
PRACTICE = re.compile("gate5-practice(-[a-z0-9]{1,20})?")
CLI = "5.71.0"  # the one version that the writer of the sitting takes
STAGES = ("before", "closed", "control")
SECRET_STAGES = {"store": ("BACKUP_B2_KEY_ID", "BACKUP_B2_APPLICATION_KEY"), "mail": ("BACKUP_RESEND_API_KEY",), "stripe": ("BACKUP_RECOVERY_STRIPE_KEY",)}
MARK = "PRACTICE ONLY, made-up values, no real account behind any of them"
SENDER = "PRACTICE NOT REAL <andre@zbestmedia.com>"  # the name before the address tells these mails from those of production
DOCKERFILE = {**{n: "services/%s-py/Dockerfile" % n for n in ("legal", "compliance", "finance", "seo")}, "ledger": "services/ledger-rust/Dockerfile",
              **dict.fromkeys(("coordinator", "observer", "backup-trigger"), "deploy/docker/maintenance/Dockerfile")}


class Stop(SystemExit):
    def __init__(self, text):
        super().__init__("STOP: " + text)


def need(ok, text):
    if not ok:
        raise Stop(text)


def plan(repo):
    """The rehearsal and its plan, out of the repository that is practised."""
    tests = Path(repo).resolve() / "devtools/gate5_tests"
    need((tests / "real_programs.py").is_file(), "no rehearsal at %s: give the folder of the repository with --repo" % tests)
    sys.path[:0] = [str(tests), str(tests.parents[1] / "deploy/gate5")]
    sys.dont_write_bytecode = True
    import real_programs
    import test_gate5_runner2_round30_real as today
    return real_programs, today.TODAY


class Paper:
    """What Walk needs of its Railway: variables and start commands. Nothing runs."""

    def __init__(self, names):
        self.variables, self.start = {n: {} for n in names}, {}


def next_due(now):
    """11:00 UTC of the next day, as in the sitting: nothing is due while we practise."""
    return (int(now) // 86400 + 1) * 86400 + 11 * 3600


def made(repo, now=None):
    rp, today = plan(repo)
    random = {}
    rp.value = lambda role: random.setdefault(tuple(role), secrets.token_hex(32))  # Walk asks for every invented value here
    paper = Paper(rp.ADDRESS)
    walk = rp.Walk(paper)
    need(walk.cp.GENERATED and len(rp.ADDRESS) == 8, "the plan has changed: eight services are expected")
    now = int(time.time()) if now is None else now
    walk.first_due = next_due(now)
    stages = {}

    def keep(stage):
        stages[stage] = {"variables": json.loads(json.dumps(paper.variables)), "start": {k: list(v) for k, v in paper.start.items()}}
    def own_key():
        """The Ledger's own key AND its entry in the Ledger's list of callers (r30/TEXTS-B.md, part 1: not in the plan yet). With the key alone the real Ledger refuses its supervisor and nothing ever opens: seen here on 2027-01-01."""
        ledger, token = paper.variables["ledger"], rp.value(("ledger", "LEDGER_SERVICE_TOKEN"))
        callers = {**json.loads(ledger["LEDGER_CALLERS"]), hashlib.sha256(token.encode()).hexdigest(): walk.cp.grant("ledger-supervisor", "ledger_supervisor")}
        ledger.update(LEDGER_SERVICE_TOKEN=token, LEDGER_CALLERS=json.dumps(callers))
    import sitting_runner
    # 1. as production stands before the sitting: applications without a supervisor, the Ledger at its old port. An owner refuses an empty volume, so this comes first
    walk.before_the_sitting(today)
    walk.write_secrets()
    walk.apply("compliance-commission")
    for n in ("legal", "finance", "seo"):  # their Compliance and Legal tokens come with the addresses, in the next stage: a token without an address ends the program
        for name in [k for k in paper.variables[n] if k not in today[n]]:
            paper.variables[n].pop(name)
    for n in rp.OWNERS:
        paper.variables[n].update({"BACKUP_LAUNCH_ENABLED": "0", "RAILWAY_RUN_UID": "0"})
    paper.start["compliance"] = sitting_runner.COMMISSION_ONE_SHOT.split()
    paper.variables["ledger"].update(LEDGER_BIND_ADDR="[::]")  # the Ledger wants the brackets
    own_key()
    keep("before")
    # 2. the plan itself, up to the last owner activation
    paper.start.pop("compliance")
    walk.apply("closed-configuration")
    walk.write_secrets()
    for phase in ("ledger-switch", "routing", "owner-activation"):
        walk.apply(phase)
    own_key()
    keep("closed")
    # 3. coordinator and observer
    walk.apply("control-activation")
    paper.variables["observer"]["BACKUP_ALERT_FROM"] = SENDER
    keep("control")
    for stage in stages.values():
        for n in rp.ADDRESS:
            stage["variables"][n]["RAILWAY_DOCKERFILE_PATH"] = DOCKERFILE[n]
    return {"mark": MARK, "made_at": now, "first_due": walk.first_due, "stages": stages}


def problems(repo, values, due=True):
    """Every rule of the programs themselves that can be asked without running them. [] is good."""
    rp, _ = plan(repo)
    sys.path[:0] = [str(Path(repo).resolve() / "deploy/docker/maintenance"), str(Path(repo).resolve() / "deploy/docker/maintenance/cold")]
    import admin_entrypoint
    import backup_config
    import cold_config
    found = []
    if values.get("mark") != MARK or set(values.get("stages", {})) != set(STAGES):
        return ["this is no values file of the practice run"]
    last = values["stages"]["control"]["variables"]
    for n in rp.OWNERS:
        env = {k: v for k, v in last[n].items() if not k.startswith("RAILWAY_")}
        for raw in [k for k in env if k in backup_config.RAW_FILES]:  # the entrypoint turns these into files before the supervisor looks
            env.pop(raw)
        try:
            cold_config.config(env, cold_config.COMMANDS[n])
        except ValueError as e:
            found.append("%s: its supervisor would refuse: %s" % (n, e))
    key = last["ledger"].get("LEDGER_SERVICE_TOKEN", "")
    if hashlib.sha256(key.encode()).hexdigest() not in json.loads(last["ledger"].get("LEDGER_CALLERS", "{}")):
        found.append("ledger: its own key is not in its list of callers: its supervisor would be refused and nothing would open")
    for n, role in (("coordinator", "coordinator"), ("observer", "observer")):
        try:
            admin_entrypoint.configuration(last[n], [role])
        except ValueError as e:
            found.append("%s would refuse: %s" % (n, e))
    try:
        admin_entrypoint.configuration({**last["backup-trigger"], "BACKUP_LAUNCH_ENABLED": "1"}, ["trigger"])
    except ValueError as e:
        found.append("backup-trigger would refuse: %s" % e)
    ahead = values["first_due"] - time.time()
    if due and not 0 < ahead < 2 * 86400:  # of no matter once the first backup has come
        found.append("the first backup is due %s: give `later`, then this line again" % ("in the past" if ahead <= 0 else "more than two days ahead"))
    text = json.dumps(values)
    if re.search(r"[sr]k_live_", text):
        found.append("a LIVE key of Stripe is in the file: take the file away and make that key new at Stripe")
    for stage, s in values["stages"].items():
        if s["variables"]["finance"].get("FIN_STRIPE_LIVE") != "0":
            found.append("%s: Finance is not in test mode" % stage)
        for n, v in s["variables"].items():
            found += ["%s, %s: %s refers to another service, and a secret never does" % (stage, n, k) for k, x in v.items() if "${{" in x]
    return found


def place(out):
    out = Path(os.path.abspath(os.path.expanduser(out)))
    need(not any((p / ".git").exists() for p in (out, *out.parents)), "%s lies in a repository: choose a folder outside" % out)
    return out


def load(out):
    f = place(out) / "values.json"
    need(f.is_file() and not f.is_symlink(), "there is no %s: give `make` first" % f)
    need(stat.S_IMODE(f.stat().st_mode) == 0o600 and f.stat().st_uid == os.getuid(), "%s can be read by others: take it away and make it again" % f)
    return json.loads(f.read_text())


def save(out, values, new):
    out = place(out)
    f = out / "values.json"
    if new:
        need(not f.exists(), "%s is there already. Railway may hold these values: use them, or give `wipe` first" % f)
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        out.chmod(0o700)
    part = out / ("values.part-%d" % os.getpid())
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as w:
        json.dump(values, w)
        w.flush()
        os.fsync(w.fileno())
    os.replace(part, f)
    return f


class Railway:
    """The command line of Railway, with the very words the writer of the sitting uses: the value goes in by stdin and stands in no command."""

    def __init__(self, project, environment):
        for x in (project, environment):
            need(re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", x or "") is not None, "the two numbers of the practice project are needed: --project and --environment")
        self.project, self.environment = project, environment
        said = self.call(["railway", "--version"])
        need(said.strip() == "railway " + CLI, "this is %s, and the sitting takes `railway %s` only" % (said.strip()[:40] or "no answer", CLI))

    @staticmethod
    def call(args, value=None):
        given = {"stdin": subprocess.DEVNULL} if value is None else {"input": value}
        try:
            r = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90, **given)
        except FileNotFoundError:
            raise Stop("the command `railway` is not installed on this computer") from None
        except subprocess.TimeoutExpired:
            raise Stop("Railway gave no answer in 90 seconds. Give the same command again: nothing is lost by it") from None
        need(r.returncode == 0, "Railway refused `%s`. Are you signed in (`railway login`)? Then give the same command again" % " ".join(args[:3]))
        return r.stdout

    def words(self, action, service):
        return ["railway", "variable", action, "--project", self.project, "--environment", self.environment, "--service", service]

    def read(self, service):
        """Its variables, and only if Railway itself says that this is the practice project."""
        v = json.loads(self.call([*self.words("list", service), "--json"]))
        name = v.get("RAILWAY_PROJECT_NAME", "")
        need(name != PRODUCTION and PRACTICE.fullmatch(name) is not None, "Railway says that this project is called %r. Only a project named gate5-practice is written to. Nothing was written" % name[:60])
        need(v.get("RAILWAY_PROJECT_ID") == self.project and v.get("RAILWAY_ENVIRONMENT_ID") == self.environment and v.get("RAILWAY_SERVICE_NAME") == service,
             "Railway answers for another project, environment or service than %s. Nothing was written" % service)
        return v

    def write(self, service, name, value):
        self.call([*self.words("set", service), name, "--stdin", "--skip-deploys"], value)


def put(railway, wanted, before=()):
    """{service: {name: value}} to Railway: every service is asked who it is before the first value is written. Returns what differs afterwards, by name."""
    there = {n: railway.read(n) for n in wanted}
    n_written, began = 0, time.monotonic()
    for n, values in wanted.items():
        for name, value in sorted(values.items()):
            if there[n].get(name) != value:
                railway.write(n, name, value)
                n_written += 1
        print("%s: done" % n, flush=True)
    took = time.monotonic() - began
    after = {n: railway.read(n) for n in wanted}
    wrong = ["%s %s" % (n, name) for n, values in wanted.items() for name, value in sorted(values.items()) if after[n].get(name) != value]
    gone = ["%s %s" % (n, name) for n, names in dict(before).items() for name in names if name in after.get(n, {})]
    print("written: %d values in %.0f s (%.1f s each)" % (n_written, took, took / max(1, n_written)))
    return wrong, gone


def hidden(name):
    while True:
        one = getpass.getpass("%s (you will not see it): " % name).strip()
        if name != "BACKUP_RECOVERY_STRIPE_KEY" and re.match("(sk|rk|whsec|pk)_", one) or name == "BACKUP_RESEND_API_KEY" and not one.startswith("re_"):
            print("This is the key of another account. Nothing of it was kept.")
            continue
        if re.match(r"\s*[A-Z_]+\s*=", one) or not 20 <= len(one) <= 200 or not one.isascii() or any(c.isspace() for c in one):
            print("That does not look like one key. Copy only the key itself.")
            continue
        if name == "BACKUP_RECOVERY_STRIPE_KEY" and not one.startswith("rk_test_"):
            print("This is not a read-only TEST key: it has to begin with rk_test_. Nothing of it was kept.")
            continue
        print("%d characters were read." % len(one))
        return one


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("make", "check", "set", "later", "words", "wipe"))
    p.add_argument("--repo")
    p.add_argument("--out", required=True)
    p.add_argument("--stage", choices=(*STAGES, *SECRET_STAGES))
    p.add_argument("--project")
    p.add_argument("--environment")
    p.add_argument("--observer-volume-is-new", action="store_true")
    p.add_argument("--only", choices=sorted(DOCKERFILE))
    a = p.parse_args(argv)
    if a.what == "wipe":
        f = place(a.out) / "values.json"
        f.unlink(missing_ok=True)
        print("gone: %s" % f)
        return 0
    need(a.repo, "--repo is needed: the folder of the repository")
    if a.what == "make":
        values = made(a.repo)
        bad = problems(a.repo, values)
        need(not bad, "the values would not work: " + "; ".join(bad))
        print("made: %s\n%d values for 8 services, all made up on this computer. None was shown." % (save(a.out, values, True), sum(len(v) for v in values["stages"]["control"]["variables"].values())))
        return 0
    values = load(a.out)
    if a.what == "later":
        need(values.get("reached", -1) < STAGES.index("control") or a.observer_volume_is_new,
             "the observer may have started already, and its volume keeps the old date for good. Ask Claude: he gives it a new practice volume first")
        values["first_due"] = next_due(time.time())
        for s in values["stages"].values():
            if "BACKUP_FIRST_DUE_UTC_SECONDS" in s["variables"]["observer"]:
                s["variables"]["observer"]["BACKUP_FIRST_DUE_UTC_SECONDS"] = str(values["first_due"])
        save(a.out, values, False)
        print("moved: the first backup is due %s UTC. BACKUP_FIRST_DUE_UTC_SECONDS of the observer is %d (no secret). Nothing else has changed" % (time.strftime("%Y-%m-%d %H:%M", time.gmtime(values["first_due"])), values["first_due"]))
        return 0
    bad = problems(a.repo, values, due=a.what == "set" and a.stage in STAGES)
    need(not bad, "; ".join(bad))
    if a.what == "check":
        print("GOOD: the values fit the programs. First backup was or is due: %s UTC" % time.strftime("%Y-%m-%d %H:%M", time.gmtime(values["first_due"])))
        return 0
    if a.what == "words":
        for stage in STAGES:
            print("%s: start commands %s" % (stage, json.dumps({k: " ".join(v) for k, v in values["stages"][stage]["start"].items()}, indent=1)))
        return 0
    need(a.stage, "--stage is needed")
    order = (*STAGES, "after")  # the three hidden stages have no order among themselves
    at, reached = order.index(a.stage if a.stage in STAGES else "after"), values.get("reached", -1)
    need(at >= reached, "stage `%s` came before what is on Railway now (`%s`). It would put old values back. Nothing was written" % (a.stage, order[reached]))
    need(at <= reached + 1, "stage `%s` comes too early: first `%s`. Nothing was written" % (a.stage, order[min(reached + 1, 3)]))
    railway = Railway(a.project, a.environment)
    gone = {}
    if a.stage in SECRET_STAGES:
        typed = {name: hidden(name) for name in SECRET_STAGES[a.stage]}
        wanted = {{"mail": "observer", "stripe": "coordinator"}[a.stage]: typed} if a.stage != "store" else {n: dict(typed) for n in ("coordinator", "ledger", "legal", "compliance", "finance", "seo")}
    else:
        wanted = values["stages"][a.stage]["variables"]
        if a.stage != "before":  # a name that the plan takes away
            earlier = values["stages"][STAGES[STAGES.index(a.stage) - 1]]["variables"]
            gone = {n: sorted(set(earlier[n]) - set(v)) for n, v in wanted.items() if set(earlier[n]) - set(v)}
    if a.only:
        wanted, gone = {a.only: wanted[a.only]}, {k: v for k, v in gone.items() if k == a.only}
    for n in wanted:
        railway.read(n)  # refuses before anything is noted or written
    save(a.out, {**values, "reached": at}, False)
    wrong, gone = put(railway, {n: v for n, v in wanted.items() if v}, gone)
    for x in gone:
        print("TAKE AWAY on Railway (Variables, the three dots, Remove): " + x)
    need(not wrong, "not as it was written: " + ", ".join(wrong))
    if gone:
        print("NOT YET: take away what stands above, then give the same line again.")
        return 1
    print("GOOD: Railway holds what stage `%s` needs. Nothing runs with it until somebody presses Deploy." % a.stage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
