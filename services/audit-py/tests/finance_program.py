"""finance-py's REAL app as a process of its own behind HTTP on 127.0.0.1, for test_19_finance.py. Its stand-ins are its own
test set-up's: the evidence ledger, Legal's and Compliance's answers, and Stripe's simulator behind the real Stripe adapter.

One JSON line of settings on standard input; one JSON line out: the address and the tokens. After that each input line
``[act, {...}]`` is something Andre, the client, his bank, Stripe, Legal or Compliance does, answered with one line. A
process, because both services have a ``ports`` and a ``clock``."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2] / "finance-py"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
os.environ["FIN_SERVICE_TOKEN"] = "test-fin-service-token-do-not-use-0123456"  # its api.py wants one at import


class Finance:
    def __init__(self, given: dict):
        import helpers as h
        import test_stripe_incoming as si
        from ports import SowPrice

        self.h, self.si, self.price, self.folder = h, si, SowPrice, given["folder"]
        self.new(given["now"])

    def new(self, now: str, card: str = "1") -> None:
        """Another Finance, empty, behind the same address: a start of the process takes seconds."""
        folder = Path(tempfile.mkdtemp(dir=self.folder))
        back = "https://portal.example.com/pay/back"  # the portal's page, as in production
        self.si.SUCCESS = self.si.CANCEL = back
        env = {"FIN_STRIPE_SUCCESS_URL": back, "FIN_STRIPE_CANCEL_URL": back, "FIN_CARD_PREPAYMENTS": card}
        self.x = self.si.make({**self.si.keys.__wrapped__(folder), **env})
        self.sim, self.legal = self.x.sim, self.x.f["legal"]
        self.legal.sow_prices = {}
        self.reported, self.reports = set(), True
        self.time(now)

    async def app(self, scope, receive, send) -> None:
        await self.x.app(scope, receive, send)

    def facts(self) -> dict:
        return {"token": self.h.SERVICE_TOKEN, "caller": self.h.CALLERS["audit_desk"], "other": self.h.CALLERS["seo_02"]}

    # ---- the world outside
    def time(self, now: str) -> None:
        self.x.clock.at = datetime.fromisoformat(now)
        for sid, doc in self.sim.sessions.items():  # Stripe reports each page that ended
            if doc["status"] == "expired" and sid not in self.reported and self.reports and not self.sim.fail_next:
                self.si.sent(self.x, "checkout.session.expired", {"id": sid, "object": "checkout.session"})
                self.reported.add(sid)

    def stripe_reports(self, yes: bool) -> None:
        """False: the endpoint at Stripe has a wrong address, nothing of it arrives."""
        self.reports = yes

    def accepted(self, acceptance: str, price: str | None, in_force: bool = True) -> None:
        self.legal.sow_prices[acceptance] = self.price(True, True, in_force, price)

    def legal_answers(self, yes: bool) -> None:
        self.legal.available = yes

    def allow(self, client: str, yes: bool) -> None:
        self.x.f["compliance"].activations = {client: {"allowed": yes, "jurisdiction": "US-CA"}}

    def stripe_down(self, times: int) -> None:
        self.sim.fail_next = [500] * times

    def andre(self, invoice: str, what: str) -> int:
        body = {"request_id": self.h.rid(), "content_sha256": self.x.svc.db["invoices"][invoice]["content_sha256"]}
        path, more = "decision", {"decision": what}
        if what.startswith("void"):  # "void with pages": his act for an invoice whose pages are over (ADR 0061, a draft)
            path, more = "void", {"reason": "client_cancelled", "close_pages": what != "void"}
        return self.x.post(f"/fin/v1/invoices/{invoice}/{path}", {**body, **more}, andre=self.h.ANDRE_TOKEN).status_code

    def pay(self, url: str, method: str = "card", settle: bool = True) -> str:
        sid = next(s for s, doc in self.sim.sessions.items() if doc["url"] == url)
        payment = self.sim.pay(sid, method=method, settle=settle)
        self.si.sent(self.x, "checkout.session.completed", {"id": sid, "object": "checkout.session"})
        return payment

    def wire(self, invoice: str) -> None:
        """The price arrives in the bank, with the invoice's id."""
        from test_one_register import feed

        feed(self.x, 1, token=invoice)

    def fails(self, payment: str) -> None:
        self.sim.pis[payment].update(status="requires_payment_method")
        sid = next(s for s, doc in self.sim.sessions.items() if doc.get("payment_intent") == payment)
        self.si.sent(self.x, "checkout.session.async_payment_failed", {"id": sid, "object": "checkout.session"})

    def settles(self, payment: str) -> None:
        self.sim.succeed(payment)
        sid = next(s for s, doc in self.sim.sessions.items() if doc.get("payment_intent") == payment)
        self.si.sent(self.x, "checkout.session.async_payment_succeeded", {"id": sid, "object": "checkout.session"})

    def refund(self, payment: str, cents: int | None = None) -> None:
        self.sim.refund(payment, cents)
        charge = {"id": self.sim.pis[payment]["latest_charge"], "object": "charge", "payment_intent": payment}
        self.si.sent(self.x, "charge.refunded", charge)

    def dispute(self, payment: str) -> str:
        case = self.sim.dispute(payment)
        self.si.sent(self.x, "charge.dispute.created", {"id": case, "object": "dispute", "payment_intent": payment})
        return case

    def decided(self, case: str, won: bool) -> None:
        self.sim.close_dispute(case, won=won)
        kind = "charge.dispute.funds_reinstated" if won else "charge.dispute.closed"
        self.si.sent(self.x, kind, {"id": case, "object": "dispute"})

    # ---- what is true there, for the test to compare with
    def invoices(self) -> list[dict]:
        return list(self.x.svc.db["invoices"].values())

    def pages(self) -> list[str]:
        return [doc["status"] for doc in self.sim.sessions.values()]


def main() -> None:
    import uvicorn

    given = json.loads(sys.stdin.readline())
    out, sys.stdout = sys.stdout, sys.stderr  # only answers go to the test
    finance = Finance(given)
    server = uvicorn.Server(uvicorn.Config(finance.app, host="127.0.0.1", port=0, log_level="warning", lifespan="off", interface="asgi3"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    print(json.dumps({**finance.facts(), "url": f"http://127.0.0.1:{port}"}), file=out, flush=True)
    for line in sys.stdin:
        act, kw = json.loads(line)
        say: Callable = getattr(finance, act)
        try:
            said = {"said": say(**kw)}
        except Exception as e:  # noqa: BLE001 - the test shows it
            said = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(said), file=out, flush=True)
    os._exit(0)


if __name__ == "__main__":
    main()
