"""The programs that really run on Railway, on one Linux machine: every service in a network, mount and process space of its own, with the real entrypoint, supervisor, applications, coordinator, observer and trigger.

Round 30, item 2. The variables come from the frozen phases (phase_templates) and the credential plan, never from what a check wants to read, so a step that asks for something the programs do not do is seen here.
Synthetic values only, no network but the one it makes, nothing outside its own temporary directory. Needs root.
What is a stand-in, always: Railway itself, B2, mail, orchestrator, stripe-gateway, detection and the portal. The Ledger is the real program only with LEDGER_BIN=<server binary>; without it stand_in_ledger.py answers.
Without IPv6 on the machine every wildcard address is the IPv4 one; IPV6 says which it was."""
import contextlib
import ctypes
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
OWNERS = ("ledger", "legal", "compliance", "finance", "seo")
ADMIN = ("coordinator", "observer", "backup-trigger")
ADDRESS = {n: "10.77.0.%d" % (11 + i) for i, n in enumerate((*OWNERS, *ADMIN))}
CLONE_NEWNS, CLONE_NEWNET, CLONE_NEWPID = 0x20000, 0x40000000, 0x20000000
MS_RDONLY, MS_REMOUNT, MS_BIND, MS_REC, MS_PRIVATE = 1, 32, 4096, 16384, 1 << 18
IMAGE = {  # by hand from the last lines of each service's Dockerfile
    "ledger": (["--port-var", "LEDGER_PORT", "--state-file-var", "LEDGER_LOG_PATH", "--secret-file", "LEDGER_CALLERS_FILE", "--", "/usr/local/bin/ledger-server"], {"LEDGER_LOG_PATH": "/data/ledger/ledger.jsonl"}),
    "legal": (["--port-var", "LEGAL_PORT", "--state-dir-var", "LEGAL_DATA_DIR"], {"LEGAL_DATA_DIR": "/data/legal"}),
    "compliance": (["--port-var", "COMPLIANCE_PORT", "--state-dir-var", "COMPLIANCE_DATA_DIR"], {"COMPLIANCE_DATA_DIR": "/data/compliance"}),
    "finance": (["--port-var", "FIN_PORT", "--state-dir-var", "FIN_DATA_DIR", "--secret-file", "FIN_STRIPE_SECRET_KEY_FILE", "--secret-file", "FIN_STRIPE_WEBHOOK_SECRET_FILE",
                 "--secret-file", "FIN_RECEIPT_RESEND_KEY_FILE"], {"FIN_DATA_DIR": "/data/finance"}),
    "seo": (["--port-var", "SEO_PORT", "--state-dir-var", "SEO_DATA_DIR", "--secret-file", "SEO_LOG_HASH_KEY_FILE", "--secret-file", "SEO_GSC_SERVICE_ACCOUNT_FILE", "--secret-file", "SEO_PERPLEXITY_API_KEY_FILE"],
            {"SEO_DATA_DIR": "/data/seo"})}
libc = ctypes.CDLL(None, use_errno=True)


def system(call, *args):
    if call(*args) != 0:
        raise OSError(ctypes.get_errno(), call.__name__ + " " + repr(args))


def mount(what, where, kind=None, flags=0, data=None):
    system(libc.mount, *[x.encode() if isinstance(x, str) else x for x in (str(what), str(where), kind)], ctypes.c_ulong(flags), data)


def ipv6():
    try:
        socket.socket(socket.AF_INET6).close()
        return Path("/proc/net/if_inet6").exists()
    except OSError:
        return False


# ---- the network, by netlink: a machine may have no `ip`
def attribute(kind, data):
    return struct.pack("HH", 4 + len(data), kind) + data + b"\0" * (-len(data) % 4)


def netlink(kind, flags, body):
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0) as s:
        s.bind((0, 0))
        s.send(struct.pack("IHHII", 16 + len(body), kind, flags | 5, 1, 0) + body)
        answer = struct.unpack("i", s.recv(65536)[16:20])[0]
        if answer != 0:
            raise OSError(-answer, "netlink %d" % kind)


def link_message(index=0, flags=0):
    return struct.pack("BxHiII", 0, 0, index, flags, flags)


def new_link(name, kind, *info):
    netlink(16, 0x600, link_message() + attribute(3, name.encode() + b"\0") + attribute(18, attribute(1, kind.encode()) + b"".join(info)))


def up(name, address=None, master=None):
    index = socket.if_nametoindex(name)
    if address is not None:
        raw = socket.inet_aton(address)
        netlink(20, 0x600, struct.pack("BBBBi", socket.AF_INET, 24, 0, 0, index) + attribute(2, raw) + attribute(1, raw))
    netlink(16, 0, link_message(index, 1) + (attribute(10, struct.pack("I", socket.if_nametoindex(master))) if master else b""))


# ---- one container
def container(spec):
    """Runs as its own program: makes the spaces, waits for its network, then is the init of the one process it starts and says how that ended."""
    system(libc.unshare, CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWPID)
    print("spaces", flush=True)
    sys.stdin.readline()
    up("lo")
    up("eth0", spec["address"])
    mount("none", "/", None, MS_REC | MS_PRIVATE)
    new = Path(spec["root"])
    mount("tmpfs", new, "tmpfs")
    for name in ("usr", "bin", "sbin", "lib", "lib64", "dev"):
        here = Path("/") / name
        if here.is_symlink():
            (new / name).symlink_to(os.readlink(here))
        elif here.exists():
            (new / name).mkdir()
            mount(here, new / name, None, MS_BIND | MS_REC)
    for name in ("etc", "proc", "tmp", "run", "opt/zbm-maintenance", "opt/venv", "app", "sys"):
        (new / name).mkdir(parents=True)
    (new / "tmp").chmod(0o1777)
    for x in ("localtime", "ssl", "alternatives", "ld.so.cache", "nsswitch.conf"):
        if (Path("/etc") / x).exists():
            (shutil.copytree if (Path("/etc") / x).is_dir() else shutil.copy)(Path("/etc") / x, new / "etc" / x, **({"symlinks": True} if (Path("/etc") / x).is_dir() else {}))
    (new / "etc/hosts").write_text("127.0.0.1 localhost\n" + "".join("%s %s.railway.internal\n" % (a, n) for n, a in ADDRESS.items()))
    (new / "etc/passwd").write_text("root:x:0:0::/root:/bin/sh\nzbm:x:10001:10001::/nonexistent:/usr/sbin/nologin\n")
    (new / "etc/group").write_text("root:x:0:\nzbm:x:10001:\n")
    for source, target in spec["binds"]:
        (new / target.lstrip("/")).mkdir(parents=True, exist_ok=True)
        mount(source, new / target.lstrip("/"), None, MS_BIND | MS_REC)
    child = os.fork()
    if child == 0:
        os.chroot(new)
        os.chdir("/")
        mount("proc", "/proc", "proc")
        os.chdir(spec["cwd"])
        os.setgroups([])
        os.setgid(spec["uid"])
        os.setuid(spec["uid"])
        os.execve(spec["command"][0], spec["command"], spec["env"])  # the program is process 1, as an image starts it
    signal.signal(signal.SIGTERM, lambda *_: Path("/proc/self"))
    init = int(Path("/proc/self/task/%d/children" % os.getpid()).read_text().split()[0])
    signal.signal(signal.SIGTERM, lambda *_: os.kill(init, signal.SIGTERM))
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


class Railway:
    """What Railway keeps of each service: its variables, its start command, its volume, its deployments."""

    def __init__(self, base, tree=ROOT, venv=None, ledger=None):
        self.base, self.tree, self.venv, self.ledger = Path(base), Path(tree), Path(venv or os.environ.get("GATE5_VENV") or self.own_packages(base)), ledger or os.environ.get("LEDGER_BIN")
        self.variables, self.start, self.running, self.n, self.logs = {n: {} for n in ADDRESS}, {}, {}, 0, {}
        up("lo")
        new_link("br0", "bridge")
        up("br0", "10.77.0.1")
        self.maintenance = self.base / "maintenance"
        shutil.copytree(self.tree / "deploy/docker/maintenance", self.maintenance)
        (self.maintenance / "vendor").rename(self.maintenance / "bin")
        (self.maintenance / "bin/restic").chmod(0o755)
        self.local = self.base / "local-bin"
        self.local.mkdir()
        # /usr/local/bin is laid over: the interpreter of this program, and python3 as the images have it
        real = Path(os.path.realpath(sys.executable))
        self.interpreter = [] if real.is_relative_to("/usr") else [(sys.base_prefix, sys.base_prefix)]
        if real.parent == Path("/usr/local/bin"):
            shutil.copy(real, self.local / real.name)
        else:
            (self.local / real.name).symlink_to(real)
        for name in ("python", "python3"):
            (self.local / name).symlink_to(real.name)
        shutil.copy(self.tree / "deploy/docker/zbm-entrypoint.sh", self.local / "zbm-entrypoint")
        (self.local / "zbm-entrypoint").chmod(0o755)
        for where in (self.local / "ledger-server", self.maintenance / "bin/ledger-server"):
            shutil.copy(self.ledger or TESTS / "stand_in_ledger.py", where)
            where.chmod(0o755)
        if not ipv6():  # the ONE change to the programs: a wildcard address is the IPv4 one
            f = self.maintenance / "cold/dual_stack.py"
            text = f.read_text()
            assert text.count("if ':' in address[0]:") == 1
            f.write_text(text.replace("if ':' in address[0]:", "if address[0] == '::': address = ('0.0.0.0', *address[1:])\n  if ':' in address[0]:"))
        for d in self.maintenance.rglob("*"):
            d.chmod(d.stat().st_mode & ~0o022)

    def user(self, name):
        """The USER of the image, or the one that Railway takes instead of it: RAILWAY_RUN_UID."""
        file = "deploy/docker/maintenance/Dockerfile" if name in ADMIN else "services/%s/Dockerfile" % ("ledger-rust" if name == "ledger" else name + "-py")
        own = [x.split()[1].split(":")[0] for x in (self.tree / file).read_text().splitlines() if x.startswith("USER ")][-1]
        return int(self.variables[name].get("RAILWAY_RUN_UID", own))

    @staticmethod
    def own_packages(base):
        """/opt/venv of the images where no virtual environment is given: the packages of this interpreter."""
        d = Path(base) / "venv/bin"
        d.mkdir(parents=True)
        (d / "python").symlink_to(os.path.realpath(sys.executable))
        return d.parent

    def volume(self, name):
        d = self.base / "volumes" / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def command_of(self, name, command):
        own, defaults = IMAGE.get(name, ([], {}))
        if name in ADMIN:
            return command or ["/opt/venv/bin/python", "-I", "-B", "/opt/zbm-maintenance/admin_launcher.py", "observer"], defaults, "/"
        cwd = "/" if name == "ledger" else "/app/services/%s-py/src" % name
        return command or ["/usr/local/bin/zbm-entrypoint", *own, *([] if name == "ledger" else ["--", "/opt/venv/bin/python", "-m", "api"])], defaults, cwd

    def spec(self, name, command=None, env=None):
        command, defaults, cwd = self.command_of(name, command or self.start.get(name))
        values = {"PATH": "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "BACKUP_LAUNCH_ENABLED": "0", **defaults, **self.variables[name], **(env or {})}
        if not ipv6():
            values = {k: "0.0.0.0" if v == "::" else v for k, v in values.items()}
        self.n += 1
        root = self.base / "roots" / str(self.n)
        root.mkdir(parents=True)
        binds = [(str(self.maintenance), "/opt/zbm-maintenance"), (str(self.venv), "/opt/venv"), (str(self.local), "/usr/local/bin"), *self.interpreter]
        if name not in ("ledger", *ADMIN):
            binds += [(str(self.tree / "services" / (name + "-py")), "/app/services/%s-py" % name), (str(self.tree / "deploy/gate5"), "/app/deploy/gate5")]
        if name != "backup-trigger":
            binds.append((str(self.volume(name)), "/volume" if name in ADMIN else "/data"))
        return {"address": ADDRESS[name], "root": str(root), "binds": binds, "command": command, "env": values, "cwd": cwd, "uid": self.user(name)}

    def deploy(self, name, command=None, env=None):
        """A new deployment: the old one of a service with a volume is stopped first."""
        self.stop(name)
        log = self.base / ("log-%s-%d" % (name, self.n + 1))
        with log.open("ab") as out:  # two writers: the thread below and the program's own stderr
            p = subprocess.Popen([sys.executable, "-B", __file__, "container", json.dumps(self.spec(name, command, env))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out)
            assert p.stdout.readline() == b"spaces\n", log.read_text()
        cable = "v%d" % self.n  # the same hardware address for every deployment of a service: nobody asks a dead one
        new_link(cable, "veth", attribute(2, attribute(1, link_message() + attribute(1, b"\x02\0\0\0\0" + bytes([int(ADDRESS[name].rsplit(".", 1)[1])])) + attribute(3, b"eth0\0") + attribute(19, struct.pack("I", p.pid)))))
        up(cable, master="br0")
        self.running[name], self.logs[name] = p, log
        threading.Thread(target=self.keep_what_it_says, args=(p.stdout, log), daemon=True).start()
        p.stdin.write(b"\n")
        p.stdin.flush()
        return p

    @staticmethod
    def keep_what_it_says(said, log):
        with said, log.open("ab") as out:
            for line in iter(said.readline, b""):
                out.write(line)
                out.flush()

    def uid(self, name):
        """As whom the program of a running service runs; None if it has ended."""
        try:
            children = Path("/proc/{0}/task/{0}/children".format(self.running[name].pid))
            status = Path("/proc", children.read_text().split()[0], "status").read_text()
        except (OSError, IndexError):
            return None
        return int(status.split("Uid:")[1].split()[0])

    def stop(self, name):
        p = self.running.pop(name, None)
        if p is not None and p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(45)
            except subprocess.TimeoutExpired:  # as the platform does it: the whole container, or its program lives on beside the next one, at the same address and volume
                with contextlib.suppress(OSError, IndexError):  # it has just ended
                    os.kill(self.process_1(p), signal.SIGKILL)
                try:
                    p.wait(20)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(20)

    @staticmethod
    def process_1(p):
        return int(Path("/proc/%d/task/%d/children" % (p.pid, p.pid)).read_text().split()[0])

    def kill(self, name):
        """The whole container at once, as when the memory runs out: no signal that anybody could answer. One that has ended by itself before is an error of the walk, and it says so."""
        p = self.running[name]
        os.kill(self.process_1(p), signal.SIGKILL)
        p.wait(20)

    def close(self):
        for n in list(self.running):
            with contextlib.suppress(OSError):
                self.stop(n)

    def ended(self, name, seconds=0.0):
        """The exit code, or None while it runs."""
        end = time.monotonic() + seconds
        p = self.running[name]
        while p.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        return p.poll()

    def said(self, name):
        return self.logs[name].read_text(errors="replace")

    def get(self, name, path="/health", port=27001, headers=None):
        """(status, body) or (None, why)."""
        c = http.client.HTTPConnection(ADDRESS[name], port, timeout=5)
        try:
            c.request("GET", path, headers=headers or {})
            r = c.getresponse()
            return r.status, r.read(65536).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as e:
            return None, type(e).__name__
        finally:
            c.close()

    def serves(self, name):
        """200 if the application behind the supervisor answers; 503 if only the closed supervisor does; else what came."""
        code, body = self.get(name)
        return 503 if code == 200 and '"open":false' in body else code

    def health(self, name, seconds=25.0, port=27001):
        """What a health check of Railway would get: 200 as soon as it is one, the last answer after `seconds`, or how the program ended. One that does not listen yet is waited for, half a minute more."""
        end = time.monotonic() + seconds
        while True:
            code = self.ended(name)
            if code is not None:
                return "ended %d" % code
            answer = self.get(name, port=port)
            if answer[0] == 200 or time.monotonic() > end + (30 if answer[0] is None else 0):
                return answer[0]
            time.sleep(0.2)

    def control(self, name, body, path="/status", port=27002, token=None):
        """What the authenticated control port of a supervisor, the coordinator or the observer says, asked with their own client."""
        sys.path.insert(0, str(self.maintenance / "cold"))
        import owner_wire
        client = owner_wire.Client.__new__(owner_wire.Client)
        client.member, client.host, client.port, client.key = name, ADDRESS[name], port, token or self.variables["coordinator"]["BACKUP_COORD_TOKEN"]
        try:
            return client.call(path, body)
        except owner_wire.Refused as e:
            return {"refused": str(e)}

    def supervisor(self, name):
        s = self.control(name, {"member": name, "boot": "discover"})
        return {k: s.get(k) for k in ("member", "phase", "fenced", "child_pid", "run", "failure")} if "refused" not in s else s


# ---- the values and the plan
def value(role):
    return hashlib.sha256(("rehearsal:" + ".".join(role)).encode()).hexdigest()


def plan():
    sys.path[:0] = [str(ROOT / "deploy/gate5")]
    import credential_plan
    import phase_templates
    return phase_templates.templates()["phases"], credential_plan


class Walk:
    """The frozen phases, applied to a Railway: only their operations, and the writer's names."""
    LEGACY = "http://ledger.railway.internal:8090"

    def __init__(self, railway):
        self.r = railway
        self.phases, self.cp = plan()
        self.first_due = int(time.time()) + 86400

    def secrets(self, names=None):
        """{service: {name: value}} of the credential plan, or of those names that are there already."""
        cp, out = self.cp, {}
        have = lambda slot: names is None or slot[1] in names.get(slot[0], ())  # noqa: E731
        for role in cp.ROLES:
            for slot in cp.slots(role):
                if have(slot):
                    out.setdefault(slot[0], {})[slot[1]] = value(role) if role[1] not in ("BACKUP_B2_KEY_ID", "BACKUP_B2_APPLICATION_KEY") else value(role)[:25]
        for slot, callers in cp.CALLERS.items():
            if have(slot):
                out.setdefault(slot[0], {})[slot[1]] = json.dumps({n: value(source) for n, source in callers.items() if have(source)} | ({"dashboard": value(("seo", "dashboard"))} if slot[0] == "seo" else {}))
        if have(cp.LEDGER_MAP):
            out.setdefault("ledger", {})["LEDGER_CALLERS"] = json.dumps({hashlib.sha256(value(r).encode()).hexdigest(): cp.grant(*g) for r, g in cp.LEDGER.items() if have(r)})
        return out

    def before_the_sitting(self, names):
        """The services that run today, with today's names of variables, invented values and the legacy Ledger."""
        for service, ns in names.items():
            v = self.r.variables[service]
            v.update(self.secrets(names).get(service, {}))
            v.update({"LEDGER_SERVICE_URL": self.LEGACY} if "LEDGER_SERVICE_URL" in ns else {}, PORT="27001", RAILWAY_RUN_UID="0", **{n: "::" for n in ns if n.endswith("_BIND_ADDR")})
            for n in ns:
                if n not in v and n not in ("LEDGER_SERVICE_URL",) and not n.startswith("BACKUP_"):
                    v[n] = self.other(service, n)
        self.r.variables["ledger"].update(PORT="8090")

    @staticmethod
    def other(service, name):
        """An invented value for a variable that the plan leaves alone."""
        given = {"FIN_STRIPE_INCOMING": "1", "FIN_STRIPE_LIVE": "0", "FIN_STRIPE_SECRET_KEY": "sk_" + "test_" + "a" * 32, "FIN_STRIPE_WEBHOOK_SECRET": "whsec" + "_" + "b" * 32,
                 "FIN_STRIPE_SUCCESS_URL": "https://example.com/paid", "FIN_STRIPE_CANCEL_URL": "https://example.com/not-paid", "FIN_LEGAL_URL": "http://legal.railway.internal:27001",
                 "SEO_FINANCE_URL": "http://finance.railway.internal:27001", "SEO_LOG_HASH_KEY": value(("seo", "log")), "LEDGER_LOG_PATH": "/data/ledger/ledger.jsonl", "SEO_KILLED_CAPABILITIES": ""}
        return given[name] if name in given else "/data/" + service if name.endswith("_DATA_DIR") else value((service, name))

    def apply(self, phase, service=None):
        """The operations of a frozen phase (of one service only, for an owner activation); the services they touch."""
        touched = []
        for o in next(p for p in self.phases if p["name"] == phase).get("operations", ()):
            a = o["arguments"]
            name = a.get("serviceId", "")[12:-1]
            if name not in ADDRESS or service not in (None, name):
                continue
            touched.append(name)
            if o["tool"] == "set_variables":
                self.r.variables[name].update({k: v.replace("${{coordinator.RAILWAY_PRIVATE_DOMAIN}}", "coordinator.railway.internal").replace("<approved-first-due-unix-seconds>", str(self.first_due))
                                               if "RAILWAY" not in v or "coordinator" in v else self.reference(v) for k, v in a["variables"].items()})
            elif o["tool"] == "delete_variables":
                for n in a["names"]:
                    self.r.variables[name].pop(n, None)
            elif a.get("startCommand"):
                self.r.start[name] = a["startCommand"].split()
        return sorted(set(touched))

    @staticmethod
    def reference(v):
        for n in ADDRESS:
            v = v.replace("${{%s.RAILWAY_PRIVATE_DOMAIN}}" % n, n + ".railway.internal")
        return v

    def write_secrets(self):
        for service, values in self.secrets().items():
            if service in ADDRESS:
                self.r.variables[service].update({k: v for k, v in values.items() if (service, k) not in self.cp.FORBIDDEN})


def can_run():
    """None, or why the real programs cannot run here."""
    if sys.platform != "linux":
        return "only Linux has these spaces"
    if os.geteuid() != 0 and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0:
        return "neither root nor sudo without a password"
    python = Path(os.environ["GATE5_VENV"]) / "bin/python" if os.environ.get("GATE5_VENV") else sys.executable
    if subprocess.run([str(python), "-c", "import uvicorn, fastapi, httpx, cryptography, pydantic"], capture_output=True).returncode != 0:
        return "the packages of the applications (deploy/python/requirements.lock.txt) are not installed: set GATE5_VENV"
    if subprocess.run([*as_root(), "unshare", "--net", "--mount", "true"], capture_output=True).returncode != 0:
        return "this machine gives no network space"
    return None


def as_root():
    kept = ["%s=%s" % (k, os.environ[k]) for k in ("GATE5_VENV", "LEDGER_BIN") if os.environ.get(k)]
    return [] if os.geteuid() == 0 else ["sudo", "-n", "env", *kept]


class Sitting:
    """The steps from today to the first backup, done as the frozen plan says. found: each place where a program does not do what the step needs. Where the walk could not go on, `repaired` names what was changed to go on."""

    def __init__(self, railway, names):
        self.r, self.w, self.found, self.repaired, self.seen = railway, Walk(railway), [], [], {}
        self.w.before_the_sitting(names)
        sys.path[:0] = [str(ROOT / "deploy/gate5")]
        import sitting_runner
        self.sr = sitting_runner

    def deploy(self, step, names, seconds=10.0, port=None):
        for n in names:
            self.r.deploy(n)
            self.seen[step, n] = self.r.health(n, seconds, port=port or int(self.r.variables[n].get("PORT", "27001")))

    def differs(self, step, what):
        self.found.append([step, what])

    def opened(self, seconds=90.0):
        """Whether the coordinator opened all five; it ends, or they are open, or the time is over."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.r.ended("coordinator") is None:
            if all(self.r.supervisor(n).get("phase") == "OPEN" for n in OWNERS):
                return True
            time.sleep(0.2)
        return False

    def log(self, name):
        """What the close files of the activations hold of a service: its lines in the platform's log, as they stand there."""
        return {"deployment_id": name, "deployment_created_at": "2026-01-01T00:00:00Z", "captured_at": "2026-01-01T00:00:01Z", "lines": [x for x in self.r.said(name).splitlines() if x.startswith("ZBM_BACKUP ")]}

    def business(self):
        """Round 31: what the runner says of the real last lines of the coordinator and of the five owners, and the words they end with."""
        time.sleep(0.3)
        said = self.sr.supervisor_lines({n: self.log(n) for n in ("coordinator", *OWNERS)}, ("coordinator", *OWNERS))
        try:
            self.sr.business_is_open(said)
            return ["open", said["coordinator"][-1]["reason"], *sorted({said[n][-1]["reason"] for n in OWNERS})]
        except self.sr.Refused as e:
            return [str(e), said["coordinator"][-1]["reason"]]

    def closes(self, step, judge):
        """The runner's own judgement of the real lines."""
        try:
            return judge()
        except self.sr.Refused as e:
            self.differs(step, "the log does not let the step close: " + str(e))

    def the_close_of_control(self, step):
        """No mail can leave this machine: with the real lines the runner misses only the delivery; with that one line as it would be after a delivery it closes."""
        logs, due = {n: self.log(n) for n in ("coordinator", "observer", *OWNERS)}, int(self.r.variables["observer"]["BACKUP_FIRST_DUE_UTC_SECONDS"])
        try:
            self.sr.all_are_open(logs, due, "first")
            self.seen[step, "the runner, without a delivery"] = "passes"
        except self.sr.Refused as e:
            self.seen[step, "the runner, without a delivery"] = str(e)
        logs["observer"]["lines"] = [x.replace('"UNKNOWN"', '"ACCEPTED"').replace('"provider_message_ids": []', '"provider_message_ids": ["first", "second"]') for x in logs["observer"]["lines"]]
        self.closes(step, lambda: self.sr.all_are_open(logs, due, "first"))

    def control_file(self, name, file="owner-state.json"):
        return self.r.volume(name) / "control" / file

    def again_from_closed(self):
        """What puts a broken first start right while there is no backup: the control files away, the five deployed, then the coordinator."""
        for n in ("coordinator", *OWNERS):
            self.r.stop(n)
            self.control_file(n, "run.json" if n == "coordinator" else "owner-state.json").unlink(missing_ok=True)
        for n in OWNERS:
            self.r.deploy(n)
        self.r.deploy("coordinator")

    def word(self, name):
        """The reason in the last line that a supervisor wrote into the platform's log."""
        time.sleep(0.3)
        lines = [json.loads(x.split(" ", 1)[1]) for x in self.r.said(name).splitlines() if x.startswith("ZBM_BACKUP ")]
        return lines[-1]["reason"] if lines else None

    def stores(self):
        return {n: {str(p.relative_to(self.r.volume(n))): p.stat().st_size for p in (self.r.volume(n) / n).rglob("*") if p.is_file()} for n in OWNERS}

    def until_the_activations(self):
        r, w = self.r, self.w
        self.deploy("today", ("ledger", "legal", "finance", "seo"))
        self.deploy("closed-configuration", w.apply("closed-configuration"))
        w.write_secrets()
        self.deploy("secret-commit", ("ledger", "legal", "compliance", "finance", "seo", "coordinator", "observer"))
        w.apply("compliance-commission")
        r.deploy("compliance", command=self.sr.COMMISSION_ONE_SHOT.split())
        self.seen["compliance-commission", "one-shot"] = (r.ended("compliance", 60), "COMMISSIONED_CLOSED" in r.said("compliance"))
        self.deploy("compliance-commission", ("compliance",))
        w.apply("ledger-switch")
        self.deploy("ledger-switch", ("ledger", "compliance"))
        w.apply("routing")
        self.deploy("routing", ("ledger",))
        self.deploy("owner-limits", ("ledger", "legal", "finance", "seo"))
        for step, service in (("ledger-switch", "ledger"), ("routing", "ledger"), ("owner-limits", "ledger")):
            if self.seen[step, service] != 200:
                self.differs(step, "the Ledger does not run")
        for n in ("legal", "finance", "seo"):
            if self.seen["owner-limits", n] != 200 and not self.may_have_ended(n, "owner-limits"):
                self.differs("owner-limits", n + " does not run")

    def may_have_ended(self, name, step):
        """What the runner allows at this close (CANNOT_RUN)."""
        first, runs = self.sr.CANNOT_RUN.get(name, (step, step))
        at = self.sr.SITTING_STEPS.index
        return at(first) <= at(step) < at(runs)

    def activations(self):
        r, w = self.r, self.w
        for n in OWNERS:
            step = "owner-activation:" + n
            for first in self.sr.MUST_RUN_FIRST[step][0]:
                if first in ADMIN and (first not in r.running or r.ended(first) is not None):
                    self.differs(step, first + " must run first, and it cannot")
            w.apply("owner-activation", n)
            self.deploy(step, (n,), 1.5)
            if str(self.seen[step, n]).startswith("ended"):
                self.differs(step, "the supervisor refuses to start")
                gone = [k for k in list(r.variables[n]) if k.endswith("_ONBOARDING_CALLER_TOKEN")]
                self.repaired.append([n, "without " + ", ".join(gone)])
                for k in gone:
                    r.variables[n].pop(k)
                self.deploy(step, (n,), 1.5)
            self.closes(step, lambda n=n: self.sr.owner_is_closed({n: self.log(n)}, n))
            r.deploy(n)  # a second try is allowed: nothing was begun
            self.seen[step, "again"] = r.health(n, 1.5)
            self.seen[step, "supervisor"] = {k: v for k, v in r.supervisor(n).items() if k in ("member", "phase", "fenced", "refused")}

    def control(self):
        r, w, step = self.r, self.w, "control-activation"
        w.apply(step)
        for n in ("coordinator", "observer"):
            r.deploy(n)
            if r.ended(n, 4) is not None and self.word(n) == "EXPLICIT_SUPERVISOR_ROOT_PROFILE_REQUIRED":
                self.differs(step, n + " refuses to start")
                r.variables[n]["RAILWAY_RUN_UID"] = "0"
                self.repaired.append([n, "with RAILWAY_RUN_UID=0"])
        r.stop("observer")
        if "RAILWAY_RUN_UID" in r.variables["coordinator"]:
            r.deploy("coordinator")
        if not self.opened():
            self.differs(step, "the coordinator does not open the five: " + ", ".join(sorted(n + " " + str(r.supervisor(n)["failure"]["type"]) for n in OWNERS if r.supervisor(n).get("failure"))))
            r.deploy("coordinator")  # the cause is still there: the fenced Ledger has to be deployed again first
            self.seen[step, "a second try while the Ledger is fenced"] = (r.ended("coordinator", 60), self.word("coordinator"))
            r.variables["ledger"]["LEDGER_SERVICE_TOKEN"] = value(("ledger", "shared"))
            self.repaired.append(["ledger", "with LEDGER_SERVICE_TOKEN"])
            before = self.stores()
            r.deploy("ledger")
            r.deploy("coordinator")
            self.seen[step, "opened after the Ledger and the coordinator were deployed again"] = self.opened()
            self.seen[step, "the coordinator says"] = self.word("coordinator")
            after = self.stores()
            self.seen[step, "the stores kept every file"] = all(after[n].get(f, -1) >= size for n in OWNERS for f, size in before[n].items())
        self.seen[step, "health"] = {n: r.serves(n) for n in OWNERS}
        self.seen[step, "each owner says"] = {n: self.word(n) for n in OWNERS}
        self.seen[step, "the coordinator's own health"] = json.loads(r.get("coordinator")[1])["open"]
        v = r.variables["seo"]
        code, body = r.get("coordinator", "/seo/v1/status", headers={"Authorization": "Bearer " + v["SEO_SERVICE_TOKEN"], "X-SEO-Caller-Token": value(("seo", "dashboard")),
                                                                      "X-Andre-Approval-Token": v["SEO_ANDRE_APPROVAL_TOKEN"]})
        self.seen[step, "D16"] = (code, json.loads(body)["kill_switches"]["capabilities_by_env"] if code == 200 else None)
        r.deploy("observer")
        time.sleep(1.5)
        self.seen.update({("who runs", n): r.uid(n) for n in ("coordinator", "observer")})
        self.seen[step, "observer"] = r.control("observer", {"kind": "monitor_status"}, port=27003).get("monitoring", {}).get("state")
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "1"
        r.deploy("backup-trigger", command=[*r.start["coordinator"][:-1], "test-alert", "1"])  # no network here: nobody knows whether the mail went
        self.seen[step, "test alert"] = (r.ended("backup-trigger", 100), json.loads(r.said("backup-trigger").splitlines()[-1])["delivery"])
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "0"
        self.the_close_of_control(step)

    def reopen(self, *command):
        """The command of a person; (its exit code, whether all five are open, the coordinator's last word)."""
        r = self.r
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "1"
        r.deploy("backup-trigger", command=[*r.start["coordinator"][:-1], "repair", *(command or ("reopen",))])
        end, uid = time.monotonic() + 5, 0
        while uid in (0, None) and time.monotonic() < end:
            uid = r.uid("backup-trigger")
        self.seen["who runs", "backup-trigger"] = uid
        code = r.ended("backup-trigger", 200)
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "0"
        return [code, all(r.serves(n) == 200 for n in OWNERS) and self.through() == 200, self.word("coordinator")]

    def itself(self, name, wanted, seconds=90):
        """The service is deployed once more; does the coordinator then say this by itself, and do all five serve?"""
        def said():
            return [json.loads(x.split(" ", 1)[1])["reason"] for x in self.r.said("coordinator").splitlines() if x.startswith("ZBM_BACKUP ")].count(wanted)
        before, end = said(), time.monotonic() + seconds
        self.r.deploy(name)
        while said() == before and time.monotonic() < end:
            time.sleep(0.5)
        return [said() - before, all(self.r.serves(n) == 200 for n in OWNERS)]

    def through(self):
        """What a caller gets at the coordinator's address."""
        v = self.r.variables["seo"]
        return self.r.get("coordinator", "/seo/v1/status", headers={"Authorization": "Bearer " + v["SEO_SERVICE_TOKEN"], "X-SEO-Caller-Token": value(("seo", "dashboard")),
                                                                    "X-Andre-Approval-Token": v["SEO_ANDRE_APPROVAL_TOKEN"]})[0]

    def restarts(self):
        """Ordinary restarts while there is no finished backup: what heals, what a person has to do, what stays shut."""
        r, step = self.r, "after control-activation"
        r.deploy("coordinator")
        time.sleep(3)
        self.seen[step, "coordinator deployed once more"] = [self.word("coordinator"), self.through()]
        self.seen[step, "the runner: coordinator deployed once more"] = self.business()
        for turn in ("once", "twice", "three times"):  # a clean stop: nobody has to do anything
            self.seen[step, "seo deployed once more, " + turn] = self.itself("seo", "OPENED")
        self.seen[step, "the runner: opened by itself"] = self.business()
        shut = [self.itself("seo", "STAYS_SHUT_TOO_OFTEN"), self.through()]  # within an hour: for a person
        self.seen[step, "the runner: too often"] = self.business()
        self.seen[step, "seo deployed once more, four times"] = [*shut, self.reopen()]
        r.kill("ledger")
        shut = [self.itself("ledger", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER"), self.word("ledger")]
        self.seen[step, "the runner: ledger killed"] = self.business()
        self.seen[step, "ledger killed"] = [*shut, self.reopen()]
        self.seen[step, "the runner: opened by a person"] = self.business()
        if self.through() != 200:
            self.differs(step, "a restart leaves the business shut for good")

    def application(self, name):
        """The process of the application itself, below its supervisor."""
        todo = [self.r.running[name].pid]
        while todo:
            pid = todo.pop()
            if b"native_entrypoint.py" in Path("/proc/%d/cmdline" % pid).read_bytes():
                return pid
            todo += [int(x) for x in Path("/proc/{0}/task/{0}/children".format(pid)).read_text().split()]

    def over_the_limit(self):
        """Red team 32: a store over its backup limit, and an application that hangs, while another service is deployed."""
        r, step = self.r, "a full store and a hanging application"
        r.stop("coordinator")
        self.control_file("coordinator", "self-open.json").unlink(missing_ok=True)  # the restarts before this one are not its matter
        r.deploy("coordinator")
        time.sleep(3)
        end, answers, wrong = time.monotonic() + 40, [], []

        def calm(says):
            return says is None or set(says) == {"bad", "silent", "working", "unheard"} and says["bad"] is False and max(says["silent"], says["unheard"]) < 40

        def caller(name):
            while time.monotonic() < end:
                began = time.monotonic()
                answers.append((r.serves(name), time.monotonic() - began))
        threads = [threading.Thread(target=caller, args=(n,)) for n in ("finance", "legal", "compliance", "seo")]
        for t in threads:
            t.start()
        while time.monotonic() < end:
            wrong += [n for n in OWNERS if not calm(r.control(n, {"member": n, "boot": "discover"}).get("application"))]
            time.sleep(1)
        for t in threads:
            t.join()
        self.seen[step, "forty seconds of callers: many answers, all good, and no application is called damaged or silent"] = [len(answers) > 400, {a for a, _ in answers} == {200}, wrong]
        print("answers under load", len(answers), "slowest", round(max(s for _, s in answers), 3), file=sys.stderr)
        full = r.volume("finance") / "finance/padding.jsonl"
        full.write_bytes(b"x" * 524289)
        os.chown(full, 10001, 10001)
        self.seen[step, "finance over its limit, legal deployed once more"] = self.itself("legal", "OPENED")
        r.deploy("coordinator")  # it asks for the sizes at its first look
        end = time.monotonic() + 40
        while '"STORAGE:finance"' not in r.said("observer") and time.monotonic() < end:
            time.sleep(0.5)
        self.seen[step, "the observer tells"] = '"STORAGE:finance"' in r.said("observer")
        self.seen[step, "finance itself deployed once more"] = self.itself("finance", "OPENED")
        full.unlink()
        pid = self.application("finance")
        os.kill(pid, signal.SIGSTOP)
        time.sleep(65)
        self.seen[step, "finance hangs"] = [r.control("finance", {"member": "finance", "boot": "discover"})["application"]["silent"] >= 45, sum(r.serves(n) == 200 for n in OWNERS)]
        self.seen[step, "it hangs, and legal is deployed once more"] = [self.itself("legal", "WAITS_FOR_AN_APPLICATION")[0], sum(r.serves(n) == 200 for n in OWNERS)]
        os.kill(pid, signal.SIGCONT)
        self.seen[step, "it answers again"] = [self.opened(60), self.word("coordinator")]

    def schedule(self):
        """The trigger before the due, then a backup at a due that has come, as far as it goes without B2."""
        r = self.r
        r.deploy("backup-trigger")
        self.seen["crash-notification", "backup-trigger"] = r.ended("backup-trigger", 15)
        self.w.apply("schedule-activation")
        r.deploy("backup-trigger")
        self.seen["schedule-activation", "backup-trigger"] = r.ended("backup-trigger", 15)
        self.due_now()
        self.backup("backup-proof")

    def due_now(self):
        """A new observer whose first due has just come."""
        r = self.r
        r.stop("observer")
        shutil.rmtree(r.volume("observer"))
        r.variables["observer"]["BACKUP_FIRST_DUE_UTC_SECONDS"] = str(int(time.time()) + 1)
        r.deploy("observer")
        time.sleep(3)

    def after_a_failed_backup(self):
        """Red team 30: a killed owner after a failed backup, a due that comes while the business is shut, and an application that has printed more than a day's log."""
        r, step = self.r, "after a failed backup"
        r.kill("seo")
        run = json.loads(self.control_file("coordinator", "run.json").read_text())["run"]
        self.seen[step, "seo killed"] = self.itself("seo", "STAYS_SHUT_RUN_NOT_IDLE")
        self.seen[step, "reopen names what comes first"] = [self.reopen()[0], '{"comes_first":"repair end-backup %s"}' % run in r.said("backup-trigger"), sum(r.serves(n) == 200 for n in OWNERS)]
        self.seen[step, "end-backup"] = [self.reopen("end-backup", run)[::2], sum(r.serves(n) == 200 for n in OWNERS)]
        self.seen[step, "then reopen"] = self.reopen()
        self.due_now()
        r.kill("ledger")
        self.seen[step, "ledger killed"] = self.itself("ledger", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER")
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "1"
        r.deploy("backup-trigger")
        event, end = "SHUT:OWNER_WAS_NOT_LEFT_IN_ORDER:ledger", time.monotonic() + 40
        while event not in r.said("observer") and time.monotonic() < end:
            time.sleep(0.5)
        self.seen[step, "the observer tells"] = event in r.said("observer")
        self.seen[step, "the due comes"] = [r.ended("backup-trigger", 5), json.loads(self.control_file("coordinator", "run.json").read_text()).get("schedule")]
        self.seen[step, "reopened"] = self.reopen()
        asked, answered, end = 0, 0, time.monotonic() + 180  # it takes a few seconds; without an end a service that does not answer costs five seconds each time, two hours in all
        while asked < 1500 and time.monotonic() < end:
            asked += 1  # never more than 1500: a question that was not answered is not made good by another one
            answered += r.get("seo", "/health?" + "x" * 400)[0] == 200  # an SEO that is shut prints nothing
        if answered < 1500:
            self.differs(step, "seo was not open all the time: %d open answers to %d questions, of 1500, in at most 180 s" % (answered, asked))
        self.seen[step, "it was open all the time, and one log is turned over"] = [answered, max((f.stat().st_size for f in (r.volume("seo") / "control").glob("child-*.old.log")), default=0) > 65536]
        self.seen[step, "seo has printed more than the old limit, and its logs are bounded"] = [f.stat().st_size <= 131072 for f in sorted((r.volume("seo") / "control").glob("child-*.log"))].count(False)
        r.variables["backup-trigger"]["BACKUP_LAUNCH_ENABLED"] = "1"
        self.backup("a backup after it")

    def backup(self, step):
        r = self.r
        r.deploy("backup-trigger")
        self.seen[step, "trigger"] = r.ended("backup-trigger", 15)
        shut, end, doc = set(), time.monotonic() + 240, {}
        while time.monotonic() < end and not doc.get("trigger_failure"):
            doc = json.loads(self.control_file("coordinator", "run.json").read_text())
            shut |= {n for n in OWNERS if r.serves(n) == 503}
            time.sleep(0.3)
        self.seen[step, "shut for the copy"] = sorted(shut)
        self.seen[step, "sealed, then stopped at"] = (sorted(doc.get("seals", {})), (doc.get("trigger_failure") or {}).get("stage"))
        self.seen[step, "after it"] = {n: r.serves(n) for n in OWNERS}
        self.trouble = {} if all(r.serves(n) == 200 for n in OWNERS) else {
            "coordinator": {k: doc.get(k) for k in ("phase", "trigger_failure")}, "not done": [k.split(":", 1)[1] + " " + v["phase"] for k, v in doc["receipts"].items() if v["phase"] != "DONE"],
            "last": [k.split(":", 1)[1] for k in doc["receipts"]], **{n: {**r.supervisor(n), "relay": r.control(n, {"member": n, "boot": "discover"}).get("relay"),
                                                                       "log": max((r.volume(n) / "control").glob("child-*.log"), key=lambda f: int(f.stem[6:])).read_text()[-600:]} for n in OWNERS}}


def says_where_it_hangs(r, after=1000):
    """A walk takes nine to ten minutes. One that hangs (seen once, on GitHub, 2026-12-29) ends by itself before its caller gives it up, and says where it stood: every thread, and the last lines of every program."""
    import faulthandler
    time.sleep(after)
    try:
        for log in sorted(list(r.logs.values()), key=lambda f: f.stat().st_mtime if f.exists() else 0)[-10:]:
            print("== %s, last written %d s ago" % (log.name, time.time() - log.stat().st_mtime) if log.exists() else "== %s, not there" % log.name, *(log.read_text(errors="replace").splitlines()[-8:] if log.exists() else ()), sep="\n", file=sys.stderr)
    finally:  # also if the logs cannot be read
        print("== THE WALK HANGS: it had not ended after %d s" % after, file=sys.stderr, flush=True)
        faulthandler.dump_traceback(all_threads=True)
        os._exit(3)


def walk(names):
    import tempfile
    with tempfile.TemporaryDirectory(prefix="real-programs-") as base:
        r = Railway(base)
        s = Sitting(r, names)
        threading.Thread(target=says_where_it_hangs, args=(r,), daemon=True).start()
        try:
            for part in (s.until_the_activations, s.activations, s.control, s.restarts, s.over_the_limit, s.schedule, s.after_a_failed_backup):
                part()
        except BaseException:  # said before the closing, which may take longer than the walk is given
            traceback.print_exc()
            sys.stderr.flush()
            raise
        finally:
            r.close()
        print(json.dumps({"found": s.found, "repaired": s.repaired, "ipv6": ipv6(), "ledger": "real" if r.ledger else "stand-in", "trouble": s.trouble, "seen": [[*k, v] for k, v in s.seen.items()]}))


def guard_race():
    """The real Owner.view while a restart (it holds no lock) closes the guard between the question and the look: what the coordinator is told. The restart has to wait for the answer."""
    import tempfile
    from types import SimpleNamespace
    sys.path.insert(0, str(ROOT / "deploy/docker/maintenance/cold"))
    import owner
    import owner_wire
    with tempfile.TemporaryDirectory() as base:
        (Path(base) / "seo.lock").touch()
        o = owner.Owner.__new__(owner.Owner)
        o.source, o.member, o.child, o.phase, o.root, o.boot, o.relay_mode = Path(base), "seo", None, "SEALED_LOCKED", Path(base), "0" * 32, "CLOSED"
        o.mutex, o.worker, o.repairs = threading.RLock(), None, SimpleNamespace(worker=None)
        o.relay, o.journal = SimpleNamespace(unknown=False, active=0, counts={}), SimpleNamespace(doc={"run": None, "operations": {}}, recovered=False)
        o.guard, look = os.open(Path(base) / "seo.lock", os.O_RDWR), o.guard_identity

        restart = threading.Thread(target=o.release_guard)

        def restart_comes_in_between():
            restart.start()
            restart.join(0.3)
            return look()
        o.guard_identity = restart_comes_in_between
        try:
            with o.mutex:  # as Owner.dispatch does
                o.view()
            restart.join(5)
            print("answered, and the guard is back: %s" % (o.guard is None))
        except owner_wire.Refused as e:
            print("refused: " + str(e))


if __name__ == "__main__" and sys.argv[1:2] == ["container"]:
    sys.exit(container(json.loads(sys.argv[2])))
if __name__ == "__main__" and sys.argv[1:2] == ["walk"]:
    walk(json.loads(sys.argv[2]))
if __name__ == "__main__" and sys.argv[1:2] == ["guard-race"]:
    guard_race()
