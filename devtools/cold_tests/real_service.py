"""One of the applications of services/, for real, in a process of its own: its own code from src, its own store on the disk, its routes over loopback. Started by real_business.py.

"ledger" is the built server of services/ledger-rust if GATE5_LEDGER_SERVER names it, behind a door that can be shut; without it a double: its routes, its answers 201, 200, 409, its chain of entries in ledger.jsonl.
"stripe" is Finance's own simulator (services/finance-py/tests/stripe_sim.py) with the list of events that Stripe keeps. Synthetic data only."""
import contextlib
import datetime
import functools
import hashlib
import http.client
import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
SERVICES = Path(__file__).resolve().parents[2] / "services"
NAME, PLACE = sys.argv[1], json.loads(sys.argv[2])  # data: its store. outside: what is no part of a backup. ports: of all
LEDGER_TOKEN = "l" * 40
FIELDS = ("event_id", "department", "event_type", "actor", "subject_id", "payload_sha256", "summary")
WHY = "Founder approval (ADR 0022): the documents of ZBM as approved by me as founder."


def clock():
    """days: so many days ago the business began."""
    import clock

    class Clock(clock.SystemClock):
        days = PLACE.get("days", 0)

        def now(self):
            return super().now() - datetime.timedelta(days=self.days)
    return Clock()


def known(store):
    """There is a log already: it is no first start."""
    return any(p.stat().st_size for p in Path(store).glob("*.jsonl"))


def url(who):
    return "http://127.0.0.1:%d" % PLACE["ports"][who]


def secret(name, value):
    p = Path(PLACE["outside"]) / name
    if not p.exists():
        p.write_text(value + "\n")
        p.chmod(0o600)
    return str(p)


class Ledger:
    """away: how many more new events it takes before nobody reaches it; None: it stands."""
    away = None

    def goes_away(self, after):
        self.away = after

    def entered(self):
        """Every entry, also while nobody reaches it."""
        return self.entries

    def __init__(self):
        self.path = Path(PLACE["data"]) / "ledger.jsonl"
        self.path.touch()
        self.entries, self.lock = [json.loads(x) for x in self.path.read_bytes().splitlines()], threading.Lock()

    def answer(self, method, path, headers, body):
        with self.lock:
            if self.away is not None and (self.away <= 0 or method == "GET"):
                return None
            if path == "/ledger/entries":
                return 200, self.entries
            if path == "/ledger/verify":
                return 200, {"valid": True, "len": len(self.entries)}
            if (method, path) != ("POST", "/ledger/events"):
                return 404, {}
            event = json.loads(body)
            if set(event) != set(FIELDS):
                return 400, {}
            old = next((e for e in self.entries if e["event_id"] == event["event_id"]), None)
            if old:
                return (200 if all(old[k] == event[k] for k in FIELDS) else 409), old
            if self.away is not None:
                self.away -= 1
            e = {"kind": "event", "seq": len(self.entries), "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **event, "prev_hash": self.entries[-1]["hash"] if self.entries else "0" * 64}
            e["hash"] = hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest()
            with self.path.open("a") as f:
                f.write(json.dumps(e) + "\n")
            self.entries.append(e)
            return 201, e

    def close(self):
        pass


class TheRealLedger(Ledger):
    """The Rust server on the store; what comes to its port here is handed to it as it is."""

    def __init__(self):
        store = Path(PLACE["data"])
        store.chmod(0o700)
        told = Path(PLACE["outside"]) / "port"
        told.unlink(missing_ok=True)
        self.lock = threading.Lock()
        self.p = subprocess.Popen([os.environ["GATE5_LEDGER_SERVER"]], stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr, env={"LEDGER_SERVICE_TOKEN": LEDGER_TOKEN, "LEDGER_LOG_PATH": str(store / "ledger.jsonl"), "LEDGER_PORT": "0", "LEDGER_PORT_FILE": str(told), "LEDGER_BIND_ADDR": "127.0.0.1"})
        end = time.monotonic() + 20
        while not (told.exists() and told.read_text().strip()):
            if self.p.poll() is not None or time.monotonic() > end:
                raise RuntimeError("the Ledger does not start")
            time.sleep(.02)
        self.port = int(told.read_text())

    def hand(self, method, path, headers, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            c.request(method, path, body or None, {k: v for k, v in headers.items() if k.lower() not in ("host", "content-length", "connection")})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def answer(self, method, path, headers, body):
        with self.lock:
            if self.away is not None and (self.away <= 0 or method == "GET"):
                return None
            said = self.hand(method, path, headers, body)
            if self.away is not None and said[0] == 201:
                self.away -= 1
            return said

    def entered(self):
        return json.loads(self.hand("GET", "/ledger/entries", {"Authorization": "Bearer " + LEDGER_TOKEN}, None)[1])

    def close(self):
        self.p.terminate()
        self.p.wait(20)


class Application:
    """h: the harness of its own tests, on a store, with the real clients to the others."""

    def __init__(self, *more):
        src = SERVICES / (NAME + "-py")
        sys.path[:0] = [str(src / "src"), str(src / "tests")]
        os.environ[{"finance": "FIN"}.get(NAME, NAME.upper()) + "_SERVICE_TOKEN"] = "x" * 40  # api.py asks for one when it is imported; the harness gives its own to the application
        import helpers
        import ledger
        self.t, self.clock, self.ledger = helpers, clock(), ledger.HttpLedgerClient(url("ledger"), LEDGER_TOKEN)
        self.h, self.lock = self.make(), threading.RLock()

    def answer(self, method, path, headers, body):
        with self.lock:
            r = self.h.client.request(method, path, content=body, headers={k: v for k, v in headers.items() if k.lower() not in ("host", "content-length", "connection")})
        return r.status_code, r.content

    def tokens(self):
        t = self.t
        return {"service": t.SERVICE_TOKEN, "andre": getattr(t, "ANDRE_TOKEN", None) or t.ANDRE, "callers": t.CALLERS}


class Legal(Application):
    def make(self):
        import compliance_client
        import ports
        t = PLACE["tokens"]["compliance"]
        return self.t.Harness(env=PLACE.get("env"), data_dir=PLACE["data"], clock=self.clock, ledger=self.ledger, ports=ports.Ports(compliance=compliance_client.HttpCompliance(url("compliance"), t["service"], t["callers"]["legal_37"])))

    def contract(self, clients):
        """The founder approves the documents; the client accepts them on the page, as in client-portal-py/tests/contract_e2e_real.py."""
        import clickwrap_page
        x, rid, sha, b64 = self.h, self.t.rid, self.t.sha, self.t.b64
        x.approve_rules()

        def approved(doc, v):
            x.ok(x.apost(f"/legal/v1/documents/{doc}/versions/{v['version']}/founder-approval", {"request_id": rid(), "version_sha256": v["sha256"], "rationale": WHY, "founder_confirms": True}))
            return {"doc_id": doc, "version": v["version"], "doc_sha256": v["sha256"]}

        def accepted(client):
            sow = approved("sow_seo_audit", x.ok(x.apost("/legal/v1/documents/sow_seo_audit/versions", {"request_id": rid(), "entity": "zbm", "party_ref": "client:" + client, "variables": {"client_legal_name": "Acme LLC", "fee_usd": "1200.00"}}), 201))
            docs = [msa, sow]
            token = x.ok(x.apost("/legal/v1/client-acceptance-invitations", {"request_id": rid(), "party_ref": "client:" + client, "documents": docs, "display": {"client_legal_name": "Acme LLC", "notice_email": "legal@acme.example", "sow_number": "SOW-1", "sow_title": "SEO audit"}}), 201)["token"]
            page = clickwrap_page.page_text(x.ok(x.post("/legal/v1/portal/invitations/resolve", {"token": token}, caller="client_portal"))["blocks"]).encode()
            done = x.ok(x.post("/legal/v1/portal/acceptances", {"request_id": rid(), "token": token, "documents": [{**d, "presented_sha256": d["doc_sha256"], "affirmative_act": True} for d in docs], "presentation": "inline", "page_sha256": sha(page), "page_text_b64": b64(page),
                                                                "form_sha256": sha("form"), "signatory": {"full_name": "Sam Signer", "title": "Owner", "company": "Acme LLC"}, "ip_hmac_sha256": "e" * 64, "user_agent_hmac_sha256": "f" * 64, "hmac_key_id": "0" * 16}, caller="client_portal"), 201)
            return {**sow, "acceptance_id": next(a["acceptance_id"] for a in done["acceptances"] if a["doc_id"] == "sow_seo_audit")}
        x.ok(x.apost("/legal/v1/register/CQ-19/founder-determination", {"request_id": rid(), "founder_confirms": True, "rationale": WHY}))
        msa = approved("client_msa", x.upload("client_msa", "Master Services Agreement (test text): the same terms for every client.\n", "1.0", "zbm"))
        approved("sow_seo_audit", x.upload("sow_seo_audit", "Statement of Work for {{client_legal_name}}: SEO audit, fee {{fee_usd}} USD.\n", "1.0", "zbm", template_variables={n: {"type": "string", "max_length": 200} for n in ("client_legal_name", "fee_usd")}))
        return [accepted(client) for client in clients]
class Compliance(Application):
    def make(self):
        self.clock = self.t.FixedClock(self.t.NOW)  # its rules have a last day of validity: it lives on the day of its own tests
        h = self.t.Harness(env=PLACE.get("env"), data_dir=PLACE["data"], clock=self.clock, ledger=self.ledger)
        if known(PLACE["data"]) and PLACE.get("env", {}).get("COMPLIANCE_RECONCILE_MODE") != "1" and h.svc.observe_integrity()["integrity"]["ok"] is not True:
            raise RuntimeError("native startup observation refused")  # cold/native_entrypoint.py
        return h

    def looks(self):
        return self.h.svc.observe_integrity()["integrity"]

    def refuses(self, client, country="CA"):
        """The client does business from another country than it said: a hold on it, so its activation is no longer allowed."""
        self.h.rule(client, "zbc_brand", self.t.brand_facts(network_country_signal=country))
        return self.h.get(f"/compliance/v1/clients/{client}/activation", caller="finance_31").json()

    def activation(self, clients):
        self.h.approve_seed()
        self.h.run_controls()
        return [self.h.activate_client(client, targets=("US",), platforms=("web",)) for client in clients]


class Finance(Application):
    def make(self):
        import clients
        import httpx
        import stripe_incoming
        import stripe_sim

        class ToStripe(httpx.BaseTransport):
            def handle_request(self, request):
                with httpx.Client(trust_env=False, timeout=30) as c:
                    r = c.request(request.method, url("stripe") + request.url.raw_path.decode(), content=request.read(), headers={k: v for k, v in request.headers.items() if k != "host"})
                return httpx.Response(r.status_code, content=r.content)
        back = ("https://zbestmedia.com/pay/thanks", "https://zbestmedia.com/pay/cancelled")
        key, whsec = stripe_sim.TEST_KEY, stripe_sim.TEST_WHSEC
        env = {"FIN_STRIPE_INCOMING": "1", "FIN_STRIPE_SECRET_KEY_FILE": secret("sk", key), "FIN_STRIPE_WEBHOOK_SECRET_FILE": secret("wh", whsec), "FIN_STRIPE_SUCCESS_URL": back[0], "FIN_STRIPE_CANCEL_URL": back[1], "FIN_CARD_PREPAYMENTS": "1", **PLACE.get("env", {})}
        h = self.t.Harness(env=env, data_dir=PLACE["data"], clock=self.clock, ledger=self.ledger, stripe_in=stripe_incoming.StripeIncoming(key, whsec, False, *back, transport=ToStripe(), clock=self.clock))
        t = PLACE["tokens"]
        h.svc.ports.legal = clients.HttpLegal(url("legal"), t["legal"]["service"], t["legal"]["callers"]["finance_31"], now=self.clock.now)
        h.svc.ports.compliance = clients.HttpCompliance(url("compliance"), t["compliance"]["service"], t["compliance"]["callers"]["finance_31"])
        return h

    def ready(self):
        self.h.ready()

    def invoice(self, client, contract):
        h, rid = self.h, self.t.rid
        inv = h.ok(h.post("/fin/v1/invoices", {"request_id": rid(), "entity": "zbm", "client_id": client, "kind": "service", "lines": [{"line_code": "seo_audit_services", "quantity": 1, "unit_price": "1200.00"}], "payment_methods": ["ach", "card"], "legal_ref": contract}, caller="onboarding"), 201)["invoice"]
        return h.ok(h.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision", {"request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "approve"}, andre=self.t.ANDRE_TOKEN))["invoice"]

    def checkout(self, invoice):
        return self.h.ok(self.h.post(f"/fin/v1/invoices/{invoice}/stripe-checkout", {"request_id": self.t.rid()}, caller="onboarding"))["checkout"]

    def correction(self, name, lines, minutes=0):
        """-> (status, name of the entry or what Finance says to it). minutes: so much later by its clock."""
        day = (self.clock.now() - datetime.timedelta(hours=9)).date().isoformat()
        days, self.clock.days = self.clock.days, self.clock.days - minutes / 1440
        try:
            r = self.h.post("/fin/v1/journal/zbm/corrections", {"request_id": name, "effective_date": day, "lines": [dict(zip(("account", "subledger", "debit", "credit"), x)) for x in lines], "notes": name}, andre=self.t.ANDRE_TOKEN)
        finally:
            self.clock.days = days
        return r.status_code, r.json()["entry"]["entry_id"] if r.status_code == 201 else r.text

    def corrects(self, *lines):
        """Andre books by hand: (account, subledger, debit, credit). A string is the name that the line asks for; without one he takes any, as before."""
        name = next((x for x in lines if isinstance(x, str)), None) or "hand-" + "".join(chr(97 + int(n)) for n in str(time.time_ns()))
        status, said = self.correction(name, [x for x in lines if not isinstance(x, str)])
        assert status == 201, (status, said)
        return said

    def reverses(self, entry):
        day = (self.clock.now() - datetime.timedelta(hours=9)).date().isoformat()
        return self.h.ok(self.h.post("/fin/v1/journal/zbm/corrections", {"request_id": "back-" + entry, "effective_date": day, "reverses_entry_id": entry}, andre=self.t.ANDRE_TOKEN), 201)["entry"]["entry_id"]

    def bank_line(self, amount, token=None, sign="a"):
        """A line of the bank statement that belongs to no client, or with the name of a payout."""
        day = (self.clock.now() - datetime.timedelta(hours=9)).date().isoformat()
        return self.h.ok(self.h.post("/fin/v1/bank/events", {"request_id": self.t.rid(), "lines": [{"entity": "zbm", "account": "1010", "direction": "credit", "amount": amount, "value_date": day, "txn_ref_sha256": sign * 64, **({"reference_token": token} if token else {})}]}, caller="bank_feed"))

    def releases(self):
        """Its own job looks at the holds once more."""
        return self.h.ok(self.h.post("/fin/v1/jobs/stripe-sessions/run", {"request_id": self.t.rid()}, caller="scheduler"))["summary"]["holds_released"]

    def content_of(self, invoice):
        return self.h.svc.db["invoices"][invoice]["content_sha256"]

    def status_of(self, invoice):
        return self.h.svc.db["invoices"][invoice]["status"]

    def voids(self, invoice):
        inv = self.h.svc.db["invoices"][invoice]
        return self.h.ok(self.h.post(f"/fin/v1/invoices/{invoice}/void", {"request_id": self.t.rid(), "content_sha256": inv["content_sha256"], "reason": "issued_in_error"}, andre=self.t.ANDRE_TOKEN))

    def every_day(self):
        """Its own daily look at its books, which writes a line."""
        return self.h.svc.integrity(record=True)

    def evidence(self):
        return self.h.svc.audit_evidence(5000, 0)

    def subscribed(self):
        from stripe_webhooks import WEBHOOK_EVENTS
        return list(WEBHOOK_EVENTS)


class Seo(Application):
    def make(self):
        import compliance_client
        import finance_client
        import fixture_server
        import ports
        self.site, self.sites = fixture_server.FixtureServer(), ["site.test", "other.test"]
        fixture_server.install_site(self.site)
        for page in ("/", "/about"):
            self.site.html("other.test", page, fixture_server.home_html(canonical="http://other.test" + page))
        p, t = ports.Ports.default(), PLACE["tokens"]
        p.fetcher = self.site.site_fetcher()
        p.finance = finance_client.FinanceClient(url("finance"), t["finance"]["service"], t["finance"]["callers"]["seo_02"])
        p.compliance = compliance_client.ComplianceClient(url("compliance"), t["compliance"]["service"], t["compliance"]["callers"]["seo_02"])
        env = {k: v for k, v in PLACE.get("env", {}).items() if k.startswith("SEO_")}
        if known(PLACE["data"]) and PLACE.get("env", {}).get("ZBM_STARTUP_PROFILE", "existing-store") == "existing-store":  # as the supervisor starts it
            self.t.SeoService = functools.partial(self.t.SeoService, observe_existing_on_start=True)
        return self.t.Harness(Path(PLACE["outside"]), **env, data_dir=PLACE["data"], ledger=self.ledger, clock=self.clock, ports=p, SEO_INVOICE_VERIFICATION=None)

    def knows(self, tenant, client):
        h, rid = self.h, self.t.rid
        domain = self.sites.pop(0)  # each client has its own
        h.tenant(tenant, domains=(domain,))
        h.ok(h.post(f"/tenants/{tenant}/finance-client", {"request_id": rid(), "finance_client_id": client}, andre=True))

    def our_own(self, tenant):
        """A site of ours: its audits need no invoice."""
        self.h.tenant(tenant, kind="own", domains=("other.test",))

    def audit(self, tenant, invoice):
        h = self.h
        return h.ok(h.post(f"/tenants/{tenant}/audits", {"request_id": self.t.rid(), "domain": h.svc.tenants[tenant]["domains"][0], "scheme": "http", "paths": ["/", "/about"], "invoice_id": invoice}, andre=True), 201)["audit_id"]

    def audit_runs(self, tenant, invoice):
        """The site of the client does not answer: the audit is still at work when its process ends."""
        self.h.svc.ports.fetcher.robots = lambda *a, **k: time.sleep(600)
        said = []

        def runs():
            try:
                said.append(self.audit(tenant, invoice))
            except BaseException as exc:  # noqa: BLE001
                said.append(exc)
        threading.Thread(target=runs, daemon=True).start()
        while not self.h.svc.running_audits:
            if said:
                raise RuntimeError(repr(said))
            time.sleep(.01)
        return next(iter(self.h.svc.running_audits))

    def next_job(self):
        """Its own timetable, after a start: an audit that nobody runs any more is recorded as interrupted."""
        return self.h.ok(self.h.post("/jobs/interrupted-audits/run", {"request_id": self.t.rid()}, caller="scheduler"))

    def cut_off(self, tenant, anchored):
        """It is killed in the middle of a write: after the Ledger has taken it in, or before."""
        svc = self.h.svc

        def killed(*a):
            os._exit(9)
        if anchored:
            svc.log.append_prepared = killed
        else:
            svc._anchor = killed
        self.h.post(f"/tenants/{tenant}/finance-client", {"request_id": self.t.rid(), "finance_client_id": "another"}, andre=True)

    def report(self, tenant, audit):
        h = self.h
        r = h.ok(h.post(f"/tenants/{tenant}/audits/{audit}/client-report", {"request_id": self.t.rid(), "format": "html"}, andre=True))
        return {k: v for k, v in r.items() if k != "content"}


class Stripe:
    """The simulator, and beside it what it does not have: the account, and every event of the account, whether a webhook is subscribed for it or not."""

    def __init__(self, *more):
        sys.path[:0] = [str(SERVICES / "finance-py/src"), str(SERVICES / "finance-py/tests")]
        import stripe_sim
        self.sim, self.events, self.lock = stripe_sim.SimStripe(clock()), [], threading.RLock()
        self.declined = {}  # page: the number of its payment, whose first card was declined
        self.at, self.back, self.sent, self.disputed, self.loose = {}, {}, None, None, []  # when a thing was made that the simulator gives no time; the place in time at which a payout came back

    def answer(self, method, path, headers, body):
        import httpx
        from urllib.parse import parse_qsl, urlsplit
        with self.lock:
            at = urlsplit(path)
            if at.path == "/v1/account":
                return 200, {"object": "account", "id": "acct_test"}
            if method == "GET" and at.path.removeprefix("/v1/") in self.LISTS:
                q = dict(parse_qsl(at.query))
                rows = list(reversed({"balance_transactions": self.balance_transactions, "charges": self.charges, "refunds": self.refunds_list, "disputes": self.disputes_list, "payouts": self.payouts_list, "checkout/sessions": self.sessions_list, "payment_intents": lambda: [{**pi, "created": self.born(name)} for name, pi in self.sim.pis.items()]}[at.path.removeprefix("/v1/")]()))  # the newest first
                rows = [x for x in rows if all(x.get(k) == q[k] for k in ("charge", "payment_intent") if k in q)]  # asked for what belongs to one of them
                after = next((n + 1 for n, x in enumerate(rows) if x["id"] == q.get("starting_after")), 0)
                end = after + int(q.get("limit", 10))
                return 200, {"object": "list", "url": at.path, "has_more": len(rows) > end, "data": rows[after:end]}
            if at.path == "/v1/events":
                q = parse_qsl(at.query)
                one, types = dict(q), {v for k, v in q if k == "types[]"}
                rows = [e for e in map(json.loads, reversed(self.events)) if int(one["created[gte]"]) <= e["created"] <= int(one["created[lte]"]) and e["type"] in types]
                after = next((n + 1 for n, e in enumerate(rows) if e["id"] == one.get("starting_after")), 0)
                return 200, {"object": "list", "url": "/v1/events", "has_more": len(rows) > after + 100, "data": rows[after:after + 100]}
            r = self.sim.handle(httpx.Request(method, "https://api.stripe.com" + path, content=body, headers=headers))
            for thing in (*self.sim.charges, *self.sim.disputes, *self.sim.payouts):
                self.born(thing)
            for s in self.sim.sessions.values():  # Stripe says it of each; the simulator does not
                s.setdefault("created", int(self.sim.clock.now().timestamp()))
            return r.status_code, r.content

    def today(self):
        self.sim.clock.days = 0

    # Five lists that the simulator does not have, made of its own state at the moment they are asked for. Its lines are those of its balance, and add up to it.
    LISTS = ("balance_transactions", "charges", "refunds", "disputes", "payouts", "checkout/sessions", "payment_intents")

    @staticmethod
    def number(name):
        return int("".join(x for x in name if x.isdigit()))

    def born(self, thing):
        return self.at.setdefault(thing, int(self.sim.clock.now().timestamp()))

    def lines(self):
        """[(its place in time, the line)]. A refund has an object of its own at Stripe; the simulator only has its line. The simulator takes a payout off the balance without a line."""
        out = []
        for t in self.sim.txns.values():
            out.append((self.number(t["id"]), {**t, "source": "re_of_" + self.refund_of(t)["id"]} if t["type"] in ("refund", "refund_failure") and not t["source"].startswith("re_") else t))
        for po in self.sim.payouts.values():
            line = {"object": "balance_transaction", "fee": 0, "currency": "usd", "source": po["id"], "created": self.born(po["id"])}
            out.append((self.number(po["id"]), {**line, "id": "txn_of_" + po["id"], "type": "payout", "amount": -po["amount"], "net": -po["amount"]}))
            if po["status"] in ("failed", "canceled"):
                out.append((self.back[po["id"]], {**line, "id": "txn_back_of_" + po["id"], "type": "payout_failure", "amount": po["amount"], "net": po["amount"]}))
        return sorted(out, key=lambda x: x[0])

    def refund_of(self, t):
        """The line of the refund that this line is about: itself, or the last one of that payment and that sum before the money came back."""
        if t["type"] == "refund":
            return t
        return [x for x in self.sim.txns.values() if x["type"] == "refund" and x["source"] == t["source"] and x["amount"] == -t["amount"] and self.number(x["id"]) < self.number(t["id"])][-1]

    def balance_transactions(self):
        return [t for _, t in self.lines()]

    def charges(self):
        return [{**c, "created": self.born(c["id"])} for c in self.sim.charges.values()]

    def refunds_list(self):
        out = {}
        for t in self.sim.txns.values():
            if t["type"] == "refund" and not t["source"].startswith("re_"):
                out[t["id"]] = {"id": "re_of_" + t["id"], "object": "refund", "amount": -t["amount"], "currency": "usd", "charge": t["source"], "payment_intent": self.sim.charges[t["source"]]["payment_intent"], "status": "succeeded", "balance_transaction": t["id"],
                                "failure_balance_transaction": None, "created": t["created"]}
            elif t["type"] == "refund_failure":
                out[self.refund_of(t)["id"]].update(status="failed", failure_balance_transaction=t["id"])
        return [*out.values(), *self.loose]

    def payouts_list(self):
        return [{**po, "created": self.born(po["id"])} for po in self.sim.payouts.values()]

    def sessions_list(self):
        return [{**self.public(s), "created": self.born(s)} for s in self.sim.sessions]

    def disputes_list(self):
        return [{**{k: v for k, v in d.items() if k != "_txns"}, "balance_transactions": [self.sim.txns[t] for t in d["_txns"]], "created": self.born(d["id"])} for d in self.sim.disputes.values()]

    def headers(self):
        import stripe_incoming
        return {"Authorization": "Bearer " + self.sim.key, "Stripe-Version": stripe_incoming.API_VERSION}

    def happens(self, *events):
        out = []
        for kind, thing in events:
            body, _ = self.sim.event(kind, json.loads(json.dumps(thing)))
            self.events.append(body)
            out.append(body)
        for name in (*self.sim.charges, *self.sim.disputes, *self.sim.payouts):
            self.born(name)
        return out

    def public(self, session):
        return {k: v for k, v in self.sim.sessions[session].items() if not k.startswith("_")}

    def all_sessions(self):
        return list(self.sim.sessions)

    def all_events(self):
        return self.events

    def payout_fails(self, payment):
        with self.lock:
            self.sent["status"] = "failed"
            self.back[self.sent["id"]] = self.sim.next_n()
            return self.happens(("payout.failed", self.sent))

    def last_payout(self):
        return self.sent["id"]

    def balance(self):
        return self.sim.balance_cents()

    def signed(self, body):
        """Stripe sends an event again: the same body, a new signature."""
        return self.sim.sign(body)

    def expires(self, session):
        """The client has left the page; its day is over."""
        with self.lock:
            self.sim.sessions[session].update(status="expired", url=None)
            return self.happens(("checkout.session.expired", self.public(session)))

    def declines(self, session):
        """A card that the bank refuses: a payment that never succeeds."""
        return self.happens(("payment_intent.payment_failed", {"id": "pi_declined%d" % self.sim.next_n(), "object": "payment_intent", "status": "requires_payment_method", "client_reference_id": session}))

    def first_card_declined(self, session):
        """The page stays, and so does its payment: the next card is taken by the same one (pays)."""
        with self.lock:
            n = self.declined[session] = self.sim.next_n()
            name = "pi_%04dsim" % n
            self.sim.pis[name] = {"id": name, "object": "payment_intent", "amount": self.sim.sessions[session]["amount_total"], "amount_received": 0, "currency": "usd", "status": "requires_payment_method",
                                  "livemode": self.sim.livemode, "metadata": dict(self.sim.sessions[session]["_pi_metadata"]), "latest_charge": None, "payment_method_types": ["card"]}
            return {"payment": name, "events": self.happens(("payment_intent.payment_failed", self.sim.pis[name]))}

    def pays(self, session):
        with self.lock:
            numbers, one_more = [self.declined.pop(session)] if session in self.declined else [], self.sim.next_n
            self.sim.next_n = lambda: numbers.pop() if numbers else one_more()
            pi = self.sim.pay(session, method="card")
            self.sim.next_n = one_more
            charge = self.sim.charges[self.sim.pis[pi]["latest_charge"]]
            return {"payment": pi, "events": self.happens(("charge.succeeded", charge), ("payment_intent.succeeded", self.sim.pis[pi]), ("checkout.session.completed", self.public(session)))}

    def refunds(self, payment, cents):
        with self.lock:
            self.sim.refund(payment, cents)
            charge = self.sim.charges[self.sim.pis[payment]["latest_charge"]]
            refund = {"id": "re_%dsim" % self.sim.next_n(), "object": "refund", "amount": cents, "charge": charge["id"], "payment_intent": payment, "status": "succeeded"}
            return self.happens(("refund.created", refund), ("charge.refunded", charge), ("charge.refund.updated", refund))

    def refund_fails(self, payment, cents):
        """The money of a refund comes back."""
        with self.lock:
            charge = self.sim.charges[self.sim.pis[payment]["latest_charge"]]
            charge["amount_refunded"] -= cents
            charge["refunded"] = False
            self.sim._txn(cents, 0, charge["id"], "refund_failure")
            refund = {"id": "re_%dsim" % self.sim.next_n(), "object": "refund", "amount": cents, "charge": charge["id"], "payment_intent": payment, "status": "failed"}
            return self.happens(("refund.updated", refund), ("refund.failed", refund), ("charge.refund.updated", refund))

    def earlier(self):
        """400 days ago somebody else sold on this account: 30 payments with their fees, a refund, two payouts. -> what is left of it."""
        with self.lock:
            sim, days = self.sim, self.sim.clock.days
            sim.clock.days = days + 400
            for n in range(30):
                pi, ch = "pi_%04dold" % sim.next_n(), "ch_%04dold" % sim.next_n()
                sim.charges[ch] = {"id": ch, "object": "charge", "amount": 10000 + n, "currency": "usd", "status": "succeeded", "payment_intent": pi, "balance_transaction": sim._txn(10000 + n, 320, ch, "charge"), "failure_balance_transaction": None, "livemode": False, "amount_refunded": 0, "refunded": False}
                self.born(ch)
            sim._txn(-5000, 0, ch, "refund")
            for cents in (100000, 50000):
                self.born(sim.payout(cents, status="paid"))
            sim.clock.days = days
            return sim.balance_cents()

    def monthly_fee(self, payment, cents, kind="stripe_fee"):
        """Stripe's own charge for a month: a line that belongs to no payment, and no event for it."""
        with self.lock:
            self.sim._txn(-cents, 0, "fee_monthly", kind)
            return []

    def said(self, kind):
        """The dispute as Stripe's events and answers have it."""
        d = next(x for x in self.disputes_list() if x["id"] == self.disputed)
        return self.happens(*((k, d) for k in kind))

    def disputes(self, payment, cents=None):
        with self.lock:
            self.disputed = self.sim.dispute(payment, amount=cents)
            self.sim.charges[self.sim.pis[payment]["latest_charge"]]["disputed"] = True
            return self.said(("charge.dispute.created", "charge.dispute.funds_withdrawn"))

    def dispute_ends(self, payment, won):
        with self.lock:
            self.sim.close_dispute(self.disputed, won, fee_back=1500 if won else 0)
            return self.said(("charge.dispute.closed", "charge.dispute.funds_reinstated") if won else ("charge.dispute.closed",))

    def debits(self, session):
        """A bank debit that is under way: the page is done, the money is not there."""
        with self.lock:
            pi = self.sim.pay(session, method="us_bank_account", settle=False)
            return {"payment": pi, "events": self.happens(("checkout.session.completed", self.public(session)))}

    def settles(self, payment):
        with self.lock:
            self.sim.succeed(payment)
            session = next(s["id"] for s in self.sim.sessions.values() if s["payment_intent"] == payment)
            return self.happens(("payment_intent.succeeded", self.sim.pis[payment]), ("checkout.session.async_payment_succeeded", self.public(session)))

    def bounces(self, payment, fee=0):
        """A bank debit that fails after it had succeeded. fee: what Stripe takes for that."""
        with self.lock:
            self.sim.fail_after_success(payment, -fee)
            return self.happens(("payment_intent.payment_failed", self.sim.pis[payment]), ("charge.failed", self.sim.charges[self.sim.pis[payment]["latest_charge"]]))

    def leaves(self, payment, cents):
        """A payout is made: it is off the balance at once, and at the bank days later."""
        with self.lock:
            self.sent = p = self.sim.payouts[self.sim.payout(cents, status="in_transit")]
            return self.happens(("payout.created", p), ("payout.updated", p))

    def arrives(self, payment):
        with self.lock:
            self.sent["status"] = "paid"
            return self.happens(("payout.paid", self.sent))

    def payout_cancelled(self, payment):
        with self.lock:
            self.sent["status"] = "canceled"
            self.back[self.sent["id"]] = self.sim.next_n()
            return self.happens(("payout.canceled", self.sent))

    def refund_waits(self, payment, cents):
        """The balance does not cover it yet: the charge has it as given back, and no line moves."""
        with self.lock:
            charge = self.sim.charges[self.sim.pis[payment]["latest_charge"]]
            charge["amount_refunded"] += cents
            r = {"id": "re_%dsim" % self.sim.next_n(), "object": "refund", "amount": cents, "currency": "usd", "charge": charge["id"], "payment_intent": payment, "status": "pending", "balance_transaction": None, "failure_balance_transaction": None, "created": int(self.sim.clock.now().timestamp())}
            self.loose.append(r)
            return self.happens(("refund.created", r), ("charge.refunded", charge))

    def refund_ends(self, payment, well):
        """The oldest one that waits: it is paid, or it fails without a line."""
        with self.lock:
            r = next(x for x in self.loose if x["status"] == "pending")
            charge = self.sim.charges[r["charge"]]
            if well:
                r["status"], r["balance_transaction"] = "succeeded", self.sim._txn(-r["amount"], 0, r["id"], "refund")
                return self.happens(("refund.updated", r))
            r["status"] = "failed"
            charge["amount_refunded"] -= r["amount"]
            charge["refunded"] = False
            return self.happens(("refund.updated", r), ("refund.failed", r))

    def pays_out(self, payment, cents):
        """Less than nothing: Stripe takes back from the bank what the balance lacks."""
        with self.lock:
            self.sent = p = self.sim.payouts[self.sim.payout(cents, status="paid")]
            return self.happens(("payout.created", {**p, "status": "pending"}), ("payout.paid", p))


class Http(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        said = self.server.it.answer(self.command, self.path, dict(self.headers), body)
        if said is None:  # nobody is there
            self.close_connection = True
            return
        raw = said[1] if isinstance(said[1], bytes) else json.dumps(said[1]).encode()
        self.send_response(said[0])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    do_GET = do_POST = do


def main():
    out, sys.stdout = sys.stdout, sys.stderr
    try:
        it = {"ledger": TheRealLedger if os.environ.get("GATE5_LEDGER_SERVER") else Ledger, "legal": Legal, "compliance": Compliance, "finance": Finance, "seo": Seo, "stripe": Stripe}[NAME]()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", PLACE["ports"][NAME]), Http)
    except Exception as exc:  # noqa: BLE001 - it does not start, and says why
        out.write(json.dumps({"no": str(exc)}) + "\n")
        return 1
    server.it = it
    threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
    out.write(json.dumps({"yes": it.tokens() if isinstance(it, Application) else {"service": LEDGER_TOKEN, "andre": "", "callers": {}} if NAME == "ledger" else None}) + "\n")
    out.flush()
    for line in sys.stdin:
        name, args = json.loads(line)
        if name == "close":
            break
        try:
            value = {"yes": getattr(it, name)(*args)}
        except Exception as exc:  # noqa: BLE001
            value = {"no": type(exc).__name__ + ": " + str(exc)[:2000]}
        out.write(json.dumps(value, default=str) + "\n")
        out.flush()
    with contextlib.suppress(Exception):
        it.close() if NAME == "ledger" else it.h.svc.close()
    os._exit(0)  # also if something still works, as a process that is told to end


if __name__ == "__main__":
    sys.exit(main())
