"""The real program (``python3 -m serve``) with every neighbour as a program behind a port of this machine, and the real
command line tool against it. Run by test_21 as a child, because the tests themselves may not open a connection. Prints
one JSON object of what was seen. Only 127.0.0.1; only made-up data."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC, TOOL = HERE.parent / "src", HERE.parent / "devtools" / "andre.py"
sys.path[:0] = [str(HERE), str(SRC)]

import httpx  # noqa: E402

import ledger_program  # noqa: E402
import mail_program  # noqa: E402
import store_programs as sp  # noqa: E402
from clock import SystemClock  # noqa: E402
from office_programs import Office  # noqa: E402
from standins import MSA, ComplianceS, LegalS, World, order  # noqa: E402

OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
FINANCE = """from ports import Silent
class HttpFinance:
    def __init__(self, url, token, caller): assert url and token and caller
    def draft(self, *a): raise Silent()
    status = page = replace = find = draft
"""


def secret(name: str) -> str:
    return f"test-{name}-do-not-use-0123456789-0123456789"


def behind(program) -> str:
    """``program`` (httpx request in, httpx response out) on a port; the address."""

    class Handler(BaseHTTPRequestHandler):
        def do(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            req = httpx.Request(self.command, "http://x" + self.path, headers=dict(self.headers), content=body)
            try:
                r = program(req)
            except httpx.HTTPError:
                return self.connection.close()
            self.send_response(r.status_code)  # with a Date, as a real server
            for k, v in r.headers.items():
                if k.lower() not in ("date", "content-length", "connection"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)

        do_GET = do_POST = do

        def log_message(self, *a): ...

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def under_the_owner(env: dict, tmp: Path, port: int, post, running: list) -> dict:
    """The night as the backup's own programs do it: their entry for a child, their channel, their reading of the
    receipt. Two lines of the entry are changed here, as asked in INTERFACES.md: it does not know this service yet."""
    cold = HERE.parents[2] / "deploy" / "docker" / "maintenance" / "cold"
    text = (cold / "native_entrypoint.py").read_text()
    for old, new in (
        ("APP_PATHS={", f"APP_PATHS={{'audit':{str(SRC)!r},"),
        ("if member=='compliance' and os.environ.get('COMPLIANCE_SCHEDULER_ENABLED','').strip()=='1':", "if 1:"),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    (tmp / "entry.py").write_text(text)
    sys.path.append(str(cold))
    from clean_receipt import python_receipt
    from scheduler_channel import Parent

    ours, theirs = socket.socketpair()
    instance, out = "ab" * 16, open(tmp / "owner.log", "w+")
    more = {
        "ZBM_STARTUP_PROFILE": "existing-store",
        "COLD_INSTANCE": instance,
        "COLD_SCHEDULER_FD": str(theirs.fileno()),
        "PYTHONPATH": os.pathsep.join([str(cold), env.get("PYTHONPATH", "")]).rstrip(os.pathsep),
    }
    p = subprocess.Popen(
        [sys.executable, str(tmp / "entry.py"), "audit", "owner-1"],
        env={**env, **more},
        stdout=out,
        stderr=out,
        pass_fds=(theirs.fileno(),),
    )
    running.append((p, out))
    theirs.close()

    def ask(path: str) -> tuple:
        head = {
            "Authorization": f"Bearer {env['AUDIT_SERVICE_TOKEN']}",
            "X-Andre-Approval-Token": env["AUDIT_ANDRE_APPROVAL_TOKEN"],
        }
        try:
            with OPEN(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=head), timeout=5) as r:
                return r.status, json.loads(r.read())
        except OSError:
            return 0, {}

    until = time.monotonic() + 35  # as long as the owner waits
    while ask("/health")[0] != 200 and p.poll() is None and time.monotonic() < until:
        time.sleep(0.1)
    mails = len(post.mails)
    time.sleep(1)
    seen = {"at_first": ask("/health")[1], "quiet": len(post.mails) == mails, "proved": ask("/audit/v1/integrity")}
    parent = Parent(ours, "owner-1", instance)
    seen["resumed"] = parent.command("resume")
    seen["open"] = ask("/health")[1]
    time.sleep(1)
    seen["paused"] = parent.command("pause")
    seen["still_whole"] = ask("/audit/v1/integrity")[1].get("status")
    p.send_signal(signal.SIGTERM)
    seen["code"] = p.wait(40)
    parent.close()
    out.flush()
    out.seek(0)
    said = out.read()
    try:
        seen["receipt"] = python_receipt(said, p.pid, instance, "audit", "owner-1")
    except ValueError as e:
        seen["receipt"] = {"error": str(e), "log": said[-1500:]}
    return seen


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    tmp = Path(sys.argv[1])
    seen: dict = {}
    w = World(tmp / "world")
    detection, ledger = sp.DetectionProgram(), ledger_program.LedgerProgram()
    detection.stores["shop-1"] = None
    post = mail_program.MailProgram(SystemClock())
    legal = Office(LegalS(w), ComplianceS(w), secret("legal"), secret("legal-caller"))
    compliance = Office(LegalS(w), ComplianceS(w), secret("compliance"), secret("compliance-caller"))
    data, port = tmp / "data", free_port()
    data.mkdir(mode=0o700)
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONDONTWRITEBYTECODE": "1",
        "AUDIT_DATA_DIR": str(data),
        "AUDIT_PORT": str(port),
        "AUDIT_LEDGER_URL": behind(ledger),
        "AUDIT_LEDGER_TOKEN": ledger_program.TOKEN,
        "AUDIT_LEGAL_URL": behind(legal),
        "AUDIT_LEGAL_TOKEN": secret("legal"),
        "AUDIT_LEGAL_CALLER_TOKEN": secret("legal-caller"),
        "AUDIT_COMPLIANCE_URL": behind(compliance),
        "AUDIT_COMPLIANCE_TOKEN": secret("compliance"),
        "AUDIT_COMPLIANCE_CALLER_TOKEN": secret("compliance-caller"),
        "AUDIT_FINANCE_URL": "http://127.0.0.1:9",
        "AUDIT_FINANCE_TOKEN": secret("finance"),
        "AUDIT_FINANCE_CALLER_TOKEN": secret("finance-caller"),
        "AUDIT_DETECTION_URL": behind(detection),
        "AUDIT_DETECTION_KEY_ID": sp.KID,
        "AUDIT_DETECTION_KEY": sp.KEY,
        "AUDIT_ORCHESTRATOR_URL": behind(sp.OrchestratorProgram(detection)),
        "AUDIT_ORCHESTRATOR_TOKEN": sp.OPERATOR,
        "AUDIT_MAIL_URL": behind(post),
        "AUDIT_MAIL_KEY": mail_program.KEY,
        "AUDIT_MAIL_FROM": mail_program.SENDER,
        "AUDIT_MAIL_REPLY_TO": mail_program.REPLY,
        "AUDIT_ANDRE_EMAIL": "andre@example.com",
        "AUDIT_PORTAL_ORIGIN": "https://portal.example.com",
        "AUDIT_PORTAL_TOKEN": secret("portal"),
        "AUDIT_LINK_KEY": secret("link"),
        "AUDIT_SERVICE_TOKEN": secret("service"),
        "AUDIT_ANDRE_APPROVAL_TOKEN": secret("andre"),
        "AUDIT_PRICE_STORE_AUDIT": "750.00",
    }
    url, output, running = f"http://127.0.0.1:{port}", [], []

    def once(env_) -> list:
        """A start that ends by itself: its status and what it says."""
        r = subprocess.run(
            [sys.executable, "-m", "serve"], cwd=SRC, env=env_, capture_output=True, text=True, timeout=60
        )
        output.append(r.stdout + r.stderr)
        return [r.returncode, r.stderr]

    def health() -> tuple:
        try:
            with OPEN(url + "/health", timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
        except OSError:
            return 0, {}

    def start() -> subprocess.Popen:
        out = open(tmp / f"serve-{len(running)}.log", "w+")
        p = subprocess.Popen([sys.executable, "-m", "serve"], cwd=SRC, env=env, stdout=out, stderr=out)
        running.append((p, out))
        until = time.monotonic() + 60
        while not (health()[0] and health()[1].get("ok")) and p.poll() is None and time.monotonic() < until:
            time.sleep(0.1)
        return p

    def tool(*words: str, answer: str = "yes\n") -> list:
        more = {
            "AUDIT_DESK_URL": url,
            **{k: env[k] for k in ("PATH", "AUDIT_SERVICE_TOKEN", "AUDIT_ANDRE_APPROVAL_TOKEN")},
        }
        r = subprocess.run(
            [sys.executable, str(TOOL), *words], env=more, input=answer, capture_output=True, text=True, timeout=90
        )
        output.append(r.stdout + r.stderr)
        return [r.returncode, r.stdout + r.stderr]

    def until(words: str) -> bool:
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if words in tool("list")[1]:
                return True
            time.sleep(0.5)
        return False

    try:
        seen["nothing_set"] = once({"PATH": env["PATH"]})
        have = (SRC / "net_finance.py").exists()
        seen["finance_is_there"] = have
        if not have:
            seen["no_finance"] = once(env)
            (tmp / "later").mkdir()
            (tmp / "later" / "net_finance.py").write_text(FINANCE)
            env["PYTHONPATH"] = str(tmp / "later")
        p = start()
        seen["health"] = health()
        (tmp / "order.json").write_text(json.dumps(order(order_id="order-7001")))
        seen["new"] = tool("new", str(tmp / "order.json"))
        number = seen["new"][1].split("number is ")[-1].strip().rstrip(".")
        seen["waits_for_contract"] = until("waits for the client to accept")
        sow = {
            "doc_id": "sow_revenue_recovery",
            "version": "3.0",
            "doc_sha256": "a" * 64,
            "acceptance_id": "acc-1",
            "in_force": True,
            "sow_number": number,
            "price": "750.00",
            "currency": "USD",
            "msa_version": "5.0",
        }
        w.docs["shop-1"] = {"client_id": "shop-1", "rules_pinned": True, "msa": dict(MSA), "sows": [sow]}
        w.allow["shop-1"] = True
        seen["second"] = once(env)
        p.send_signal(signal.SIGTERM)
        seen["stopped"] = p.wait(60)
        p = start()  # the first look after a start is at once
        seen["reaches_the_invoice"] = until("its invoice is being made")
        seen["measured"] = ["POST", "/stores/measure"] in [list(x) for x in detection.seen]
        try:
            req = urllib.request.Request(
                url + "/audit/v1/portal/reports/open",
                json.dumps({"token": "x", "opened": True}).encode(),
                {"Authorization": f"Bearer {env['AUDIT_PORTAL_TOKEN']}"},
            )
            OPEN(req, timeout=10)
        except urllib.error.HTTPError as e:
            seen["portal"] = [e.code, json.loads(e.read())]
        seen["wrong_token"] = subprocess.run(
            [sys.executable, str(TOOL), "list"],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "PATH": env["PATH"],
                "AUDIT_DESK_URL": url,
                "AUDIT_SERVICE_TOKEN": env["AUDIT_SERVICE_TOKEN"],
                "AUDIT_ANDRE_APPROVAL_TOKEN": "x" * 40,
            },
        ).stdout
        guesses = http.client.HTTPConnection("127.0.0.1", port, timeout=20, source_address=("127.0.0.2", 0))
        seen["guesses"] = []
        for _ in range(12):  # from another address of this machine: his own is not touched
            guesses.request("GET", "/audit/v1/andre/orders", headers={"Authorization": "Bearer " + "g" * 40})
            r = guesses.getresponse()
            r.read()
            seen["guesses"].append(r.status)
        guesses.close()
        seen["stop"] = tool("stop", number, "a", "good", "reason")
        seen["closing"] = until("is being closed") or until("closed")
        seen["mails_to_andre"] = [m["subject"] for m in post.mails if m["to"] == ["andre@example.com"]]
        p.send_signal(signal.SIGTERM)
        seen["stopped_again"] = p.wait(60)
        seen["owner"] = under_the_owner(env, tmp, port, post, running)
        elsewhere = tmp / "empty"
        elsewhere.mkdir(mode=0o700)
        seen["empty_under_the_owner"] = once(
            {**env, "AUDIT_DATA_DIR": str(elsewhere), "ZBM_STARTUP_PROFILE": "existing-store"}
        )
        seen["new_disk"] = once({**env, "AUDIT_DATA_DIR": str(elsewhere)})
    finally:
        for p, out in running:
            if p.poll() is None:
                p.kill()
                p.wait(10)
            out.seek(0)
            output.append(out.read())
            out.close()
    words = "\n".join(output)
    hidden = [k for k, v in env.items() if k.endswith(("TOKEN", "KEY")) and v in words]
    seen["secrets_shown"] = hidden + [x for x in ("marked.person@example.com",) if x in words]
    seen["log"] = words[-1500:]
    print(json.dumps(seen))


if __name__ == "__main__":
    main()
