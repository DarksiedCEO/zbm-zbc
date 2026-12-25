"""The audit desk as a program: ``cd src && python3 -m serve``.

It reads the settings (``config.py``), builds every real client, opens the desk on its folder, and runs two things: the
worker, which looks at the jobs, and the private routes: the portal's (``/audit/v1/portal/...``), Andre's
(``/audit/v1/andre/...``) and ``/health``. With a wrong setting it says so in a sentence for each and ends with 2; a
folder that is held or a log that does not fit ends it with 3.

``/health`` is 200 while the program lives, with ``ok`` and, in plain words, what is missing. It is 503 only when a
restart would help. On SIGTERM no new look begins; the one that runs gets ``LAST_LOOK_S`` to end. If it does not, the
desk closes over it: what was begun is on the disk and is completed at the next start.

**The Finance client is not in this version.** Its place is ``net_finance.HttpFinance(address, service token, caller
token)``, built on the payment-link branch; without the file the program says so and does not start."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import config
import plain_words as words
from andre_desk import INTEGRITY, PREFIX, AndreDesk
from assemble import Office, open_desk
from clock import SystemClock
from errors import AuditError, BrokenLog
from founder import FounderGate
from kept_files import CannotSay
from net_compliance import HttpCompliance
from net_detection import HttpDetection
from net_ledger import HttpLedger
from net_legal import HttpLegal
from net_mail import HttpMail
from net_orchestrator import HttpOrchestrator
from plugs import StoreAudit
from ports import Finance, Neighbours
from rounds import Rounds
from startup_profile import existing_store_profile
from store import LOG_NAME, StoreCorrupt

NAME = "audit-py"
TICK_S = 10.0  # between two rounds; most rounds find nothing to do
LAST_LOOK_S = 20.0
STOP_FILE = "STOP"
log = logging.getLogger("audit.serve")


class CannotStart(Exception):
    """A sentence for whoever starts it."""


def finance(c: config.Config) -> Finance:
    if importlib.util.find_spec("net_finance") is None:
        raise CannotStart(
            "The Finance client is not part of this version yet (src/net_finance.py, from the payment-link branch). "
            "Without it no invoice can be made, so the desk does not start."
        )
    from net_finance import HttpFinance

    s = c.secrets
    return HttpFinance(c.urls["AUDIT_FINANCE_URL"], s["AUDIT_FINANCE_TOKEN"], s["AUDIT_FINANCE_CALLER_TOKEN"])


def stopped_by_file(folder: str) -> Callable[[str], bool]:
    """The emergency switch: the file ``STOP`` in the data folder. Empty, or not readable: every order. Otherwise one
    order number in each line."""
    path = Path(folder, STOP_FILE)

    def killed(job: str) -> bool:
        from worker import sow_number

        try:
            named = path.read_text().split()
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True
        return not named or sow_number(job) in named or job in named

    return killed


def build(c: config.Config, cut: threading.Event | None = None) -> tuple[Office, AndreDesk]:
    s, u = c.secrets, c.urls
    store = StoreAudit(
        HttpDetection(u["AUDIT_DETECTION_URL"], c.detection_key_id, c.detection_key, cut=cut),
        HttpOrchestrator(u["AUDIT_ORCHESTRATOR_URL"], s["AUDIT_ORCHESTRATOR_TOKEN"], cut=cut),
    )
    near = Neighbours(
        legal=HttpLegal(u["AUDIT_LEGAL_URL"], s["AUDIT_LEGAL_TOKEN"], s["AUDIT_LEGAL_CALLER_TOKEN"]),
        compliance=HttpCompliance(
            u["AUDIT_COMPLIANCE_URL"], s["AUDIT_COMPLIANCE_TOKEN"], s["AUDIT_COMPLIANCE_CALLER_TOKEN"]
        ),
        finance=finance(c),
        mail=HttpMail(
            u["AUDIT_MAIL_URL"], c.mail_key, c.mail_from, c.portal_origin, c.reply_to, c.settings.link_days, cut=cut
        ),
        files=None,  # type: ignore[arg-type]  # ``open_desk`` puts the folder's own in
        audits={"store_audit": store},
    )
    others = [v for k, v in s.items() if k != "AUDIT_ANDRE_APPROVAL_TOKEN"]
    office = open_desk(
        c.data_dir,
        HttpLedger(u["AUDIT_LEDGER_URL"], s["AUDIT_LEDGER_TOKEN"]),
        near,
        FounderGate.build(s["AUDIT_ANDRE_APPROVAL_TOKEN"], s["AUDIT_SERVICE_TOKEN"], others),
        SystemClock(),
        c.prices,
        link_key=s["AUDIT_LINK_KEY"].encode(),
        portal_token=s["AUDIT_PORTAL_TOKEN"],
        killed=stopped_by_file(c.data_dir),
        settings=c.settings,
        andre=c.andre,
        restored_from=c.restored_from,
        store_mb=c.store_mb,
    )
    return office, AndreDesk(office.desk, s["AUDIT_SERVICE_TOKEN"])


class Server:
    """One ASGI app over the desk, and the thread that does the work. For the backup's owner it is also the service:
    ``state.service`` with ``scheduler``, ``close`` and ``closed`` (deploy/docker/maintenance/cold)."""

    def __init__(
        self,
        office: Office,
        andre: AndreDesk,
        tick_s: float = TICK_S,
        *,
        cut: threading.Event | None = None,
        resting: bool = False,
    ):
        self.office, self.andre = office, andre
        self.scheduler = Rounds(lambda: self.office.desk.tick(), tick_s, cut or threading.Event(), resting=resting)
        office.desk.worker.leaves = self.scheduler.leaves
        self.state = SimpleNamespace(service=self)
        self.closed = False
        self._stopping = False

    @property
    def _thread(self) -> threading.Thread:
        return self.scheduler._thread

    @_thread.setter
    def _thread(self, thread: threading.Thread) -> None:
        self.scheduler._thread = thread

    def start(self) -> None:
        if self._thread.ident is None:  # it may rest already since before the server
            self.scheduler.start()

    def stop(self) -> None:
        self._stopping = True
        self.scheduler.stop()
        self.scheduler._thread.join(LAST_LOOK_S)
        self.office.close()
        self.closed = not self.scheduler.alive()  # a look that still runs can write nothing any more
        log.info("closed%s", "" if self.closed else "; a look was still under way")

    def close(self) -> None:
        if not self.closed:
            self.stop()

    def health(self) -> tuple[int, dict]:
        said = self.office.desk.health()
        dead = not self.scheduler.alive() and not self._stopping
        if self.scheduler.resting and not dead and said["why"] in (None, "WORKER_STANDS", "A_LOOK_IS_OVERDUE"):
            said = {**said, "why": None, "restart": False}
        why = (
            self.scheduler.broken
            or said["why"]
            or ("A_JOB_HAS_AN_ERROR" if said["errors"] else "WORKER_STANDS" if dead else None)
        )
        restart = said["restart"] or (dead and self.scheduler.broken is None)
        out = {
            "ok": why is None,
            "service": NAME,
            "says": words.health(why),
            "code": why,
            "restart": restart,
            "ledger": said["ledger"],
            "open": said["open"],
        }
        if self.scheduler.resting:
            out["resting"] = True  # for the backup
        return (503 if restart else 200), out

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            return await self._life(receive, send)
        if scope["type"] != "http":
            return None
        path = scope["path"]
        if path.startswith(PREFIX + "/") or path == INTEGRITY:
            return await self.andre(scope, receive, send)
        if path != "/health":
            return await self.office.portal(scope, receive, send)
        ok = scope["method"] in ("GET", "HEAD")
        status, out = self.health() if ok else (405, {"ok": False})
        data = json.dumps(out).encode()
        head = [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]
        head.append((b"content-length", str(len(data)).encode()))
        await send({"type": "http.response.start", "status": status, "headers": head})
        await send({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else data})

    async def _life(self, receive, send) -> None:
        import asyncio

        while True:
            kind = (await receive())["type"]
            if kind == "lifespan.startup":
                self.start()
            elif kind == "lifespan.shutdown":
                await asyncio.to_thread(self.stop)
            await send({"type": f"{kind}.complete"})
            if kind == "lifespan.shutdown":
                return


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines hold whole addresses
    try:
        c = config.load()
        existing, cut = existing_store_profile(), threading.Event()
        if existing and not Path(c.data_dir, LOG_NAME).is_file():
            raise CannotStart("Its folder has no log, and it was started for a store that exists. Restore it first.")
        office, andre = build(c, cut)
    except config.WrongSettings as e:
        print(
            f"{NAME} does not start. {len(e.sentences)} to mend:", *e.sentences, sep="\n- ", file=sys.stderr, flush=True
        )
        return 2
    except CannotStart as e:
        print(f"{NAME} does not start. {e}", file=sys.stderr, flush=True)
        return 2
    except BrokenLog as e:
        more = " If it was restored from a backup, set AUDIT_RESTORED_SET to the backup's name." * (
            e.reason == "THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK"
        )
        print(f"{NAME} does not start. {words.health(e.reason)}{more} [{e.reason}]", file=sys.stderr, flush=True)
        return 3
    except (CannotSay, StoreCorrupt, AuditError) as e:
        print(f"{NAME} does not start. Its folder cannot be used: {e}", file=sys.stderr, flush=True)
        return 3
    # started by the backup's owner the worker rests until the owner has proved the store and says "resume"
    app = Server(office, andre, cut=cut, resting=existing)
    if existing:  # the owner looks for a worker at rest before the server begins
        app.start()
    run(app, c.bind, c.port)
    return 0


def run(app: Server, host: str, port: int) -> None:
    import uvicorn

    import dual_stack
    import launch_guard
    from http_limits import HeadDeadlineH11Protocol

    launch_guard.apply_switch_interval(
        launch_guard.switch_interval_from_env("AUDIT_SWITCH_INTERVAL_SECONDS"), "AUDIT_SWITCH_INTERVAL_SECONDS"
    )
    with launch_guard.sigterm_exits():
        dual_stack.serve(
            uvicorn,
            app,
            host,
            port,
            NAME,
            http=HeadDeadlineH11Protocol,
            access_log=False,
            server_header=False,
            proxy_headers=False,
            limit_concurrency=64,
            timeout_keep_alive=5,
            timeout_graceful_shutdown=5,
            h11_max_incomplete_event_size=16 * 1024,
            log_level="warning",
            lifespan="on",
        )


if __name__ == "__main__":
    sys.exit(main())
