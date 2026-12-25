"""Live run of audit-py with the REAL ledger-rust binary, over loopback.

1. Every question of ``tests/ledger_program.py`` goes to the binary and to that program; both must answer alike, field
by field. So the stand-in of the tests cannot be kinder than the ledger.
2. The whole job (its other neighbours are the tests' stand-ins) runs on this ledger from the order to the delivery,
with a ledger that is killed and started again, a restart of the job, and a second start on an older copy of its disk.

usage: LEDGER_BIN=/path/to/ledger-rust/target/release/server python3 devtools/live_run.py
Stops only the processes it started. Exit 0 only when every check held. ``LIVE_WORK_DIR`` keeps its files."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

import httpx  # noqa: E402

from clock import SystemClock  # noqa: E402
from errors import BrokenLog  # noqa: E402
from ledger_program import QUESTIONS, TOKEN, LedgerProgram, comparable  # noqa: E402
from net_ledger import HttpLedger  # noqa: E402
from standins import World, order  # noqa: E402

CHECKS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    CHECKS.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'} {name}{'' if ok else f': {detail}'}", flush=True)
    if not ok and os.environ.get("GITHUB_ACTIONS") == "true":
        text = f"{name}: {detail}"[:900].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=audit-py live run::{text}", flush=True)


class Ledger:
    """The real binary with one caller, on a port of its own choice."""

    def __init__(self, binary: str, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.binary, self.folder, self.process = binary, folder, None
        self.callers, self.port_file = folder / "callers.json", folder / "port"
        grant = {"caller": "audit-py", "departments": ["audit_desk"], "scope": "write"}
        self.callers.write_text(json.dumps({hashlib.sha256(TOKEN.encode()).hexdigest(): grant}))
        self.start()

    def start(self) -> None:
        self.port_file.unlink(missing_ok=True)
        env = {
            "PATH": os.environ.get("PATH", ""),
            "LEDGER_CALLERS_FILE": str(self.callers),
            "LEDGER_PORT": "0",
            "LEDGER_PORT_FILE": str(self.port_file),
            "LEDGER_LOG_PATH": str(self.folder / "ledger.jsonl"),
        }
        with open(self.folder / "ledger.log", "ab") as out:
            self.process = subprocess.Popen([self.binary], env=env, cwd=self.folder, stdout=out, stderr=out)
        until = time.monotonic() + 30
        while time.monotonic() < until and self.process.poll() is None:
            if self.port_file.exists() and self.port_file.read_text().endswith("\n"):
                self.url = f"http://127.0.0.1:{int(self.port_file.read_text())}"
                return
            time.sleep(0.05)
        self.stop()
        raise SystemExit(f"the ledger did not start: {(self.folder / 'ledger.log').read_text()[-1500:]}")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=30)


def compare(url: str) -> None:
    program = LedgerProgram()
    with httpx.Client(trust_env=False, timeout=10) as real:
        for n, (method, path, headers, body) in enumerate(QUESTIONS, 1):
            content = json.dumps(body) if body else None
            r = real.request(method, url + path, headers=headers, content=content)
            s = program(httpx.Request(method, "http://x" + path, headers=headers, content=content))
            got, want = comparable(r.status_code, r.json()), comparable(s.status_code, s.json())
            if r.status_code >= 400:  # the words of an error are nobody's rule
                got, want = got[0], want[0]
            check(f"question {n}: {method} {path.split('?')[0]} answers {s.status_code}", got == want, (got, want))


class LiveClock(SystemClock):
    """The machine's own clock, as the real ledger has one. The walk's wish to let time pass is not heard."""

    @property
    def true(self):
        return self.now()

    def advance(self, **kw) -> None: ...


class LiveWorld(World):
    def __init__(self, folder: Path, ledger: Ledger):
        super().__init__(folder)
        self.real, self.clock = ledger, LiveClock()

    def ledger(self) -> HttpLedger:
        return HttpLedger(self.real.url, TOKEN)


def the_job(work: Path, ledger: Ledger) -> None:
    """On two real clocks. What needs days (deadlines, the keeping time) is in the tests, on made-up ones."""
    w = LiveWorld(work / "data", ledger)
    desk = w.desk()
    check("a first start writes its format and a beat on the real ledger", desk.health()["ok"], desk.health())
    said, before = w.ledger().time(), len(w.ledger().entries())
    close = said is not None and abs((said - w.clock.now()).total_seconds()) < 5
    check("the real ledger says the time in a read", close, said)
    check("and that read, and hearing it, record nothing", desk.journal.hear() and len(w.ledger().entries()) == before)
    job = desk.take(order())
    w.allow["shop-1"] = True  # the next question to Compliance would wait an hour
    w.walk(desk, job, to="AUDIT", turns=40)
    check("the job reaches the audit", desk.book.jobs[job].state == "AUDIT", desk.view(job))
    ledger.stop()
    desk.nudge(job)
    desk.tick()
    check("without the ledger nothing moves", desk.book.jobs[job].state == "AUDIT", desk.view(job))
    ledger.start()
    desk.close()
    old = work / "old"
    shutil.copytree(w.folder, old)
    desk = w.desk()
    check("a restart on the same disk is accepted", desk.health()["ok"], desk.health())
    w.walk(desk, job, to="DELIVERED", turns=40)
    check("the report is delivered", desk.book.jobs[job].state == "DELIVERED" and not w.wrong, desk.view(job))
    held = {e["event_id"] for e in w.ledger().entries()}
    check("every line has its anchor", len(held) == len(desk.log), (len(held), len(desk.log)))
    desk.close()
    shutil.rmtree(w.folder)
    shutil.copytree(old, w.folder)
    try:
        w.desk()
        check("an older disk does not start", False)
    except BrokenLog as exc:
        check("an older disk does not start", "KNOWS_MORE" in exc.reason, exc.reason)
    with httpx.Client(trust_env=False, timeout=30) as c:
        r = c.get(ledger.url + "/ledger/verify?full=1", headers={"Authorization": f"Bearer {TOKEN}"})
    check("the ledger's own chain verifies", r.status_code == 200 and r.json()["valid"] is True, r.text[:200])


def main() -> int:
    binary = os.environ.get("LEDGER_BIN")
    if not binary:
        print("LEDGER_BIN is not set: the path of the built ledger-rust server", file=sys.stderr)
        return 2
    keep = os.environ.get("LIVE_WORK_DIR") or None
    work = Path(tempfile.mkdtemp(prefix="audit-live-", dir=keep))
    started: list[Ledger] = []
    try:
        started.append(Ledger(binary, work / "ledger-1"))
        compare(started[0].url)
        started.append(Ledger(binary, work / "ledger-2"))
        the_job(work, started[1])
    finally:
        for ledger in started:
            ledger.stop()
        if not keep:
            shutil.rmtree(work)
    bad = [name for name, ok in CHECKS if not ok]
    print(f"{len(CHECKS) - len(bad)} of {len(CHECKS)} checks held", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
