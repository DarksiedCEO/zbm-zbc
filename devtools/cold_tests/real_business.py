"""The five applications, the double of the Ledger and the simulator of Stripe (real_service.py), and one ordinary client: contract, activation, invoice, card, audit, report."""
import contextlib
import json
import os
import random
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

HERE = Path(__file__).resolve().parent
APPS = ("ledger", "legal", "compliance", "finance", "seo")


class No(Exception):
    pass


class Process:
    def __init__(self, name, place):
        self.name = name
        env = {k: v for k, v in os.environ.items() if k.startswith(("PATH", "HOME", "LANG", "VIRTUAL_ENV", "TMP", "GATE5_LEDGER_SERVER"))}
        self.p = subprocess.Popen([sys.executable, "-B", "-W", "ignore", str(HERE / "real_service.py"), name, json.dumps(place)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, start_new_session=True, stderr=subprocess.DEVNULL if not os.environ.get("REAL_TALKS") else None)
        try:
            self.tokens = self.heard()
        except No:
            self.end()
            raise

    def heard(self):
        line = self.p.stdout.readline()
        if not line:
            raise No(self.name + " has ended")
        v = json.loads(line)
        if "no" in v:
            raise No(self.name + ": " + str(v["no"]))
        return v["yes"]

    def __call__(self, what, *args):
        self.p.stdin.write(json.dumps([what, args]) + "\n")
        self.p.stdin.flush()
        return self.heard()

    def end(self, clean=False):
        if self.p.poll() is None:
            if clean:
                self.p.stdin.write('["close", []]\n')
                self.p.stdin.close()
            else:
                os.killpg(self.p.pid, signal.SIGKILL)  # with the Ledger's server, if it has one
            self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except OSError:
                pass


def free(taken=set()):  # noqa: B006
    """A port for one program after the other. It lies below those that the system gives to the end of a connection: one of these may be taken in the moment before the program comes."""
    while True:
        n = random.randrange(15000, 32000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", n))
            except OSError:
                continue
        if n not in taken:
            taken.add(n)
            return n


class Business:
    """The world of the clients. clients: how many. days: so long ago all of it happened."""

    def __init__(self, base, clients=1, days=0):
        self.clients, self.days = [NS(client="acme-%d" % n, tenant="acme%d" % n) for n in range(1, clients + 1)], days
        self.base, self.ports, self.tokens, self.on = Path(base), {n: free() for n in (*APPS, "stripe")}, {}, {}
        self.stores = {m: self.base / "stores" / m for m in APPS}
        self.sent, self.lock = [], threading.RLock()
        self.doors, self.asked = {}, 0  # the port of the real gate before a service (cold_front), once somebody has put it there

    def start(self, name, **env):
        outside = self.base / "outside" / name
        outside.mkdir(parents=True, exist_ok=True)
        data = self.stores.get(name)
        if data is not None:
            data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.on[name] = p = Process(name, {"data": str(data), "outside": str(outside), "ports": self.ports, "tokens": self.tokens, "env": env, "days": self.days})
        self.tokens[name] = p.tokens
        return p

    def end(self, *names, clean=False):
        for n in names or list(self.on):
            if n in self.on:
                self.on.pop(n).end(clean)

    def ask(self, name, *what):
        with self.lock:
            return self.on[name](*what)

    def route(self, name, method, path, headers=None, body=None):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.doors.get(name) or self.ports[name], timeout=30)
        try:
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def deliver(self, body):
        """Stripe sends its event to the ordinary entrance of Finance, if a webhook is subscribed for it. -> what it hears."""
        if json.loads(body)["type"] not in self.subscribed:
            return None
        t = self.tokens["finance"]
        self.sent.append(body)
        status, _ = self.route("finance", "POST", "/fin/v1/stripe/events", {"Authorization": "Bearer " + t["service"], "X-FIN-Caller-Token": t["callers"]["rail_gateway"], "Content-Type": "application/json"}, json.dumps({"request_id": "gw-%d" % len(self.sent), "payload": body, "signature": self.ask("stripe", "signed", body)}))
        return status

    def everybody(self):
        for name in ("ledger", "stripe", "compliance", "legal", "finance", "seo"):
            self.start(name)
        self.subscribed, self.stripe_headers = set(self.ask("finance", "subscribed")), self.ask("stripe", "headers")

    def begin(self, unpaid=0):
        """The contracts, the activations, the invoices, and the pages that were opened and left. -> of each client the session that will be paid."""
        names = [c.client for c in self.clients]
        self.ask("compliance", "activation", names)
        contracts = self.ask("legal", "contract", names)
        self.ask("finance", "ready")
        for c, contract in zip(self.clients, contracts):
            c.contract, c.invoice = contract, self.ask("finance", "invoice", c.client, contract)["invoice_id"]
            for _ in range(unpaid):
                for event in self.ask("stripe", "expires", self.page(c)):
                    self.deliver(event)
            c.session = self.page(c)

    def finance(self, path, caller=None, **body):
        """What onboarding (caller) or Andre asks Finance, by the way on which everybody comes. -> the answer; a refusal is raised with its number."""
        t, self.asked = self.tokens["finance"], self.asked + 1
        who = {"X-FIN-Caller-Token": t["callers"][caller]} if caller else {"X-Andre-Approval-Token": t["andre"]}
        status, raw = self.route("finance", "POST", path, {"Authorization": "Bearer " + t["service"], "Content-Type": "application/json", **who}, json.dumps({"request_id": "way-%d" % self.asked, **body}))
        if status >= 300:
            raise No("finance: %d %s" % (status, raw.decode()[:900]))
        return json.loads(raw)

    def page(self, c):
        return self.finance(f"/fin/v1/invoices/{c.invoice}/stripe-checkout", "onboarding")["checkout"]["session_id"]

    def ordered(self, order, c, price="1200.00"):
        """The same order again is the same invoice, whether it is still known or not; another order is another one. -> its name; it is approved."""
        inv = self.finance("/fin/v1/invoices", "onboarding", request_id=order, entity="zbm", client_id=c.client, kind="service", lines=[{"line_code": "seo_audit_services", "quantity": 1, "unit_price": price}], payment_methods=["ach", "card"], legal_ref=c.contract)["invoice"]
        with contextlib.suppress(No):  # it was approved before
            self.finance(f"/fin/v1/invoices/{inv['invoice_id']}/decision", content_sha256=inv["content_sha256"], decision="approve")
        return inv["invoice_id"]

    def scope(self):
        return {"account": "acct_test", "mode": "TEST", "accepted": "none"}

    def native(self, name, path, caller=None):
        """As recovery_owner.native asks the application of that service."""
        t = self.tokens[name]
        head = {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"]}
        if caller:
            head["X-" + {"finance": "FIN", "seo": "SEO"}[name] + "-Caller-Token"] = t["callers"][caller]
        status, raw = self.route(name, "GET", path, head)
        if status != 200:
            raise No("%s %s: %d" % (name, path, status))
        return json.loads(raw)

    def pays(self):
        """Everybody pays by card, and Finance hears of it."""
        for c in self.clients:
            paid = self.ask("stripe", "pays", c.session)
            c.payment = paid["payment"]
            for event in paid["events"]:
                self.deliver(event)

    def delivers(self):
        for c in self.clients:
            self.ask("seo", "knows", c.tenant, c.client)
            c.audit = self.ask("seo", "audit", c.tenant, c.invoice)
            self.ask("seo", "report", c.tenant, c.audit)
