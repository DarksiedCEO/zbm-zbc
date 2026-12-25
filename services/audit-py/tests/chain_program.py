"""One real neighbour of the whole-chain test (test_20_whole_chain.py), as a process of its own behind HTTP on 127.0.0.1.

``chain_program.py SERVICE`` with one JSON line of settings on standard input. It builds the service's real app with that
service's own test set-up (rules approved, its own evidence ledger as a stand-in in memory), serves it with uvicorn, and
prints one JSON line: its address and what others need to call it. After that each input line ``[act, {...}]`` is something
a person or an outside company does there (Andre, Stripe, Shopify), answered with one line. The services share module names,
so each needs its own process. Time is one file for all of them: nobody's clock runs by itself."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
SERVICE = sys.argv[1]
ROOT = Path(__file__).resolve().parents[2] / SERVICE
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
GIVEN: dict = json.loads(sys.stdin.readline())
TMP = Path(tempfile.mkdtemp(prefix="part-", dir=GIVEN["folder"]))
CLIENT, WHY = "acme-1", "Founder approval (ADR 0022): approved by me as founder."
Acts = dict[str, Callable]


def now() -> datetime:
    return datetime.fromisoformat(Path(GIVEN["time"]).read_text())


def clock_of(kind: type) -> object:
    """The service's own test clock, reading the common time."""
    names = [f.name for f in dataclasses.fields(kind)]
    shared = type("SharedClock", (kind,), {"at": property(lambda self: now(), lambda self, v: None)})
    return shared(**{n: now() for n in names if n == "at"})


def compliance() -> tuple[object, dict, Acts]:
    os.environ["COMPLIANCE_SERVICE_TOKEN"] = "test-compliance-service-token-do-not-use"
    import helpers as h
    import test_service_area_gate as gate
    from clock import FixedClock
    from legal_client import HttpLegal37

    clock = clock_of(FixedClock)
    ports = h.passing_ports(clock)
    legal = GIVEN["legal"]
    ports.legal = HttpLegal37(legal["url"], legal["token"], legal["callers"]["compliance_38"], timeout=30)
    x = h.Harness(ports=ports, clock=clock)
    x.approve_seed()
    x.run_controls()
    facts = h.client_facts(targets=("US",), platforms=("web",), region="US-CA")
    del facts["claims"]["claim_file_id"]  # null there; the desk takes no null, Compliance takes the statement without it
    def expired() -> list[str]:
        """The rules whose date is over and that every US web client runs through, as Compliance's readiness names them."""
        return x.svc.readiness()["us_web_client_activation"]["blocking_now"]

    def renew() -> list[str]:
        """Runbook step H: Andre re-verifies each of them from its page, with the runbook's own tool, and approves it."""
        sys.path.append(str(ROOT / "devtools"))
        from reverify_proposal import build

        done = expired()
        for rule in done:
            row = x.get(f"/compliance/v1/register/{rule}").json()["row"]
            page = b"<p>The page of the rule, saved today (test text).</p>"
            proposal = x.propose({k: v for k, v in build(row, page, "The rule still holds.", now()).items() if k != "request_id"})
            x.approve(proposal.json()["proposal"])
        return done

    acts: Acts = {
        "expired": expired,
        "renew": renew,
        "controls": lambda: bool(x.run_controls()),
        "search": lambda result="no_match": gate.attest(x, CLIENT, result=result).status_code,
        "order_facts": lambda: facts,
    }
    return x.app, {"token": h.SERVICE_TOKEN, "callers": h.CALLERS}, acts


def legal() -> tuple[object, dict, Acts]:
    os.environ["LEGAL_SERVICE_TOKEN"] = "test-legal-service-token-do-not-use-0123"
    import helpers as h
    from clock import FixedClock

    x = h.Harness(clock=clock_of(FixedClock))
    x.approve_rules()

    def approve(doc: str, version: str, digest: str) -> None:
        body = {"request_id": h.rid(), "version_sha256": digest, "rationale": WHY, "founder_confirms": True}
        x.ok(x.apost(f"/legal/v1/documents/{doc}/versions/{version}/founder-approval", body))

    body = {"request_id": h.rid(), "founder_confirms": True, "rationale": WHY}
    x.ok(x.apost("/legal/v1/register/CQ-19/founder-determination", body))
    msa = x.upload("client_msa", "Master Services Agreement (test text).\n", "1.0", "zbm")
    approve("client_msa", "1.0", msa["sha256"])
    names = ("client_legal_name", "audit_fee_usd", "msa_version")
    text = "Audit for {{client_legal_name}}, fee {{audit_fee_usd}} USD, under MSA {{msa_version}}.\n"
    form = {n: {"type": "string", "max_length": 200} for n in names}
    sow = x.upload("sow_revenue_recovery", text, "1.0", "zbm", template_variables=form)
    approve("sow_revenue_recovery", "1.0", sow["sha256"])

    def offer(number: str, price: str) -> str:
        """Andre fills the SOW for this order and invites the client: the token of the acceptance page."""
        fill = dict(zip(names, ("Acme LLC", price, "1.0"), strict=True))
        body = {"request_id": h.rid(), "entity": "zbm", "party_ref": f"client:{CLIENT}", "variables": fill}
        s = x.ok(x.apost("/legal/v1/documents/sow_revenue_recovery/versions", body), 201)
        approve("sow_revenue_recovery", s["version"], s["sha256"])
        docs = [("client_msa", "1.0", msa["sha256"]), ("sow_revenue_recovery", s["version"], s["sha256"])]
        shown = {"client_legal_name": "Acme LLC", "notice_email": "legal@acme.example", "contact_first_name": "Pat"}
        body = {
            "request_id": h.rid(),
            "party_ref": f"client:{CLIENT}",
            "documents": [dict(zip(("doc_id", "version", "doc_sha256"), d, strict=True)) for d in docs],
            "display": {**shown, "sow_number": number, "sow_title": "Revenue Recovery Audit"},
        }
        return x.ok(x.apost("/legal/v1/client-acceptance-invitations", body), 201)["token"]

    return x.app, {"token": h.SERVICE_TOKEN, "callers": h.CALLERS}, {"offer": offer}


def finance() -> tuple[object, dict, Acts]:
    os.environ["FIN_SERVICE_TOKEN"] = "test-fin-service-token-do-not-use-0123456"
    import helpers as h
    import stripe_sim
    import test_stripe_incoming as si
    from clients import HttpCompliance, HttpLegal
    from clock import FixedClock
    from stripe_incoming import StripeIncoming

    clock = clock_of(FixedClock)
    sim = stripe_sim.SimStripe(clock)
    back = GIVEN["back"]
    port = StripeIncoming(
        stripe_sim.TEST_KEY, stripe_sim.TEST_WHSEC, False, back, back, transport=sim.transport(), clock=clock
    )
    keys = si.keys.__wrapped__(TMP) | {"FIN_STRIPE_SUCCESS_URL": back, "FIN_STRIPE_CANCEL_URL": back}
    x = h.Harness(env={**keys, "FIN_CARD_PREPAYMENTS": "1"}, clock=clock, stripe_in=port).ready()
    x.sim = sim
    le, co = GIVEN["legal"], GIVEN["compliance"]
    x.svc.ports.legal = HttpLegal(le["url"], le["token"], le["callers"]["finance_31"], timeout=30, now=clock.now)
    x.svc.ports.compliance = HttpCompliance(co["url"], co["token"], co["callers"]["finance_31"], timeout=30)

    def andre(invoice: str, what: str) -> int:
        inv = x.svc.db["invoices"][invoice]
        body = {"request_id": h.rid(), "content_sha256": inv["content_sha256"]}
        if what == "void":
            return x.post(f"/fin/v1/invoices/{invoice}/void", {**body, "reason": "client_cancelled"}, andre=h.ANDRE_TOKEN
                          ).status_code
        body["decision"] = what
        return x.post(f"/fin/v1/invoices/{invoice}/decision", body, andre=h.ANDRE_TOKEN).status_code

    def pay(url: str) -> str:
        sid = next(s for s, doc in sim.sessions.items() if doc["url"] == url)
        pi = sim.pay(sid, method="card")
        si.sent(x, "checkout.session.completed", {"id": sid, "object": "checkout.session"})
        return pi

    def refund(payment: str) -> str:
        re = sim.refund(payment)
        charge = sim.pis[payment]["latest_charge"]
        si.sent(x, "charge.refunded", {"id": charge, "object": "charge", "payment_intent": payment})
        return re

    def tell(du: str, what: str) -> None:
        payment = sim.disputes[du]["payment_intent"]
        si.sent(x, f"charge.dispute.{what}", {"id": du, "object": "dispute", "payment_intent": payment})

    def dispute(payment: str) -> str:
        du = sim.dispute(payment)
        tell(du, "created")
        return du

    def decided(dispute: str, won: bool) -> None:
        sim.close_dispute(dispute, won=won)
        tell(dispute, "closed")

    def hourly() -> int:
        """Finance's own job over pages, holds and payments."""
        return x.post("/fin/v1/jobs/stripe-sessions/run", {"request_id": h.rid()}, caller="scheduler").status_code

    def release(invoice: str) -> int:
        """Andre lets the held money go, on the ground that Compliance allows the client again."""
        r = x.post(
            f"/fin/v1/invoices/{invoice}/compliance-hold/release",
            {"request_id": h.rid(), "basis": "compliance_allow"},
            andre=h.ANDRE_TOKEN,
        )
        return r.status_code

    reported: set[str] = set()

    def reports() -> None:
        """Stripe tells Finance of each page that ended, as its endpoint is set up to (docs/deploy/railway.md)."""
        for sid in [s for s, d in sim.sessions.items() if d["status"] == "expired" and s not in reported]:
            si.sent(x, "checkout.session.expired", {"id": sid, "object": "checkout.session"})
            reported.add(sid)

    acts: Acts = {
        "reports": reports,
        "hourly": hourly,
        "release": release,
        "andre": andre,
        "dispute": dispute,
        "decided": decided,
        "pay": pay,
        "refund": refund,
        "invoices": lambda: list(x.svc.db["invoices"].values()),
        "pages": lambda: {s: d["status"] for s, d in sim.sessions.items()},
    }
    return x.app, {"token": h.SERVICE_TOKEN, "callers": {"audit_desk": h.CALLERS["audit_desk"]}}, acts


def detection() -> tuple[object, dict, Acts]:
    """With the real compliance client and the orchestrator's evidence ledger (a stand-in with ledger-rust's answers)."""
    os.environ["DETECTION_SERVICE_IDENTITY"] = "on"
    os.environ["DETECTION_SVCID_KEYS"] = json.dumps(GIVEN["keys"])
    sys.path += [str(ROOT / "devtools"), str(ROOT.parent / "audit-py" / "tests"), str(ROOT.parent / "audit-py" / "src")]
    import conftest  # noqa: F401  (sets the bearer token api reads at import)
    import api
    from _ledger_standin import TOKEN as LEDGER_TOKEN
    from _ledger_standin import StandinLedger
    import test_page_tells_the_truth as truth
    from _audit_world import Link, Made, Page, World, catalog, nodes
    from _metered_shopify import SHOP, Metered, Sale
    from _store_fakes import TOKEN, Clock, conn, write_connections, write_secret
    from joint_audit import with_reads
    from store_connector.compliance import compliance_from_env
    from store_connector.ledger import ledger_from_env
    from store_connector.service import StoreService

    ledger = with_reads(StandinLedger())
    co = GIVEN["compliance"]
    env = {
        "DETECTION_LEDGER_URL": ledger.url,
        "DETECTION_LEDGER_TOKEN_FILE": ledger.token_file,
        "DETECTION_COMPLIANCE_URL": co["url"],
        "DETECTION_COMPLIANCE_TOKEN_FILE": write_secret(TMP, "compliance.token", co["token"]),
        "DETECTION_COMPLIANCE_CALLER_TOKEN_FILE": write_secret(TMP, "caller.token", co["callers"]["revenue_recovery"]),
    }

    class Shop(Metered):
        now = property(lambda self: now())

    @dataclasses.dataclass(frozen=True)
    class Order(Sale):
        """An order of a ``World`` in a shop that can be read page by page."""

        made: Made | None = None
        at: datetime | None = None

        def node(self) -> dict:
            (one,) = nodes(World((self.made,)), self.at)
            return {"customer": None, **one}

    # What each store is made of. The page of the report is compared with a second count of the same list
    # (detection-py's tests/_audit_world.py, which imports nothing of the program).
    plain = tuple(Made(n, 2 + n * 0.6, codes=n % 2) for n in range(1, 81))
    looks_like_it = (                                   # two codes or no payment, and yet nothing to find
        Made(201, 12, codes=2, test=True), Made(202, 13, codes=2, cancelled=True), Made(203, 14, "REFUNDED", codes=2),
        Made(204, 15, codes=1, other="shipping"), Made(205, 1, "AUTHORIZED"), Made(206, 3, "PENDING"),
        Made(207, 20, "PENDING", item="mug"), Made(208, 18, item="mug"),
    )
    good_links = (*(Link(n, "good") for n in range(1, 12)), *(Link(n, "full") for n in range(12, 23)), Link(23, "blog"))
    worlds = {
        "planted": World(
            (*plain, *looks_like_it, *(Made(300 + n, 5 + n, codes=2) for n in range(3)), Made(310, 10, "PENDING"),
             Made(311, 30, "PENDING"), Made(312, 6, "AUTHORIZED")),
            (*good_links, Link(30, "gone"), Link(31, "draft"), Link(32, "empty")), sold_out=2, free=1),
        "look-alikes": World((*plain, *looks_like_it), good_links),
        "partly": World(
            (*plain[:20], *(Made(400 + n, 3 + n, codes=2, other="automatic") for n in range(20))),
            (*good_links, *(Link(500 + n, "typed") for n in range(9)))),
        "no orders": World((), good_links),
        "no menus": World(plain),
    }
    made: dict[str, World] = {}

    def fill(store: str) -> bool:
        """The shop holds this from now on."""
        at, w = now(), worlds.get(store, worlds["look-alikes"])
        made["now"] = w
        shop.orders = [Order(o.n, (at - timedelta(days=o.age)).replace(microsecond=0), made=o, at=at) for o in w.orders]
        shop._sort()
        shop.catalogs = {SHOP: {**catalog(w), **({"products": []} if store == "no products" else {})}}
        return True

    def judge(page: str) -> str:
        """Every line of "What we could judge", its numbers and reasons, and the list of orders, against the second count.
        Gives the short answer. A difference is an error of this act."""
        seen = Page(page.encode())
        truth.page_of = lambda *_: seen
        truth.check_all(made["now"], None, None)
        return seen.text.partition("The short answer")[2].partition(" What we ")[0].strip()

    seconds = Clock()  # what the reader's waiting costs; nobody really waits
    rights = ("read_orders", "read_products", "read_online_store_navigation")
    shop = Shop([], seconds, granted=rights)
    fill("planted")
    shops = {
        "none": write_connections(TMP, [], "none.json"),
        "acme": write_connections(TMP, [{**conn(CLIENT, SHOP, write_secret(TMP, "store.token", TOKEN)), "catalog_reads": True}]),
    }
    make = {
        "ledger": ledger_from_env(env),
        "transport": shop.transport,
        "now": now,
        "compliance": compliance_from_env(env),
        "payment_checks_enabled": True,  # RR_STORE_PAYMENT_CHECKS_ENABLED=1 and RR_STORE_CATALOG_READS_ENABLED=1:
        "catalog_reads_enabled": True,  # without both, and the client's own catalog_reads, measure says no
    }

    def connect(shop: str = "acme") -> bool:
        api.STORE = StoreService(connections_file=shops[shop], monotonic=seconds.monotonic, sleep=seconds.sleep, **make)
        return True

    def currency(code: str) -> bool:
        shop.currency = code
        return True

    connect("none")
    def asked() -> int:
        """Pages of a real read. measure asks for a single order, before anybody pays, and drops it."""
        return sum(1 for _, v in shop.asked if v["first"] > 1)

    acts: Acts = {
        "connect": connect,
        "currency": currency,
        "asked": asked,
        "measure": lambda: api.STORE.measure(CLIENT),
        "fill": fill,
        "judge": judge,
    }
    return api.app, {"ledger": {"url": ledger.url, "token": LEDGER_TOKEN}}, acts


def client_portal() -> tuple[object, dict, Acts]:
    import helpers as h
    from app import create_app

    le, desk = GIVEN["legal"], GIVEN["desk"]
    over = {
        "PORTAL_LEGAL_URL": le["url"],
        "PORTAL_LEGAL_SERVICE_TOKEN": le["token"],
        "PORTAL_LEGAL_CALLER_TOKEN": le["callers"]["client_portal"],
        "PORTAL_REPORT_URL": desk["url"],
        "PORTAL_REPORT_TOKEN": desk["token"],
        "PORTAL_REPORT_LINK_KEY": desk["link_key"],
    }
    return create_app(h.settings(**over)), {"origin": h.ORIGIN}, {}


PARTS = {
    "compliance-py": compliance,
    "legal-py": legal,
    "finance-py": finance,
    "detection-py": detection,
    "client-portal-py": client_portal,
}


def main() -> None:
    import uvicorn

    out, sys.stdout = sys.stdout, sys.stderr  # only answers go to the test
    app, facts, acts = PARTS[SERVICE]()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    print(json.dumps({**facts, "url": f"http://127.0.0.1:{port}"}), file=out, flush=True)
    for line in sys.stdin:
        act, kw = json.loads(line)
        try:
            said = {"said": acts[act](**kw)}
        except Exception as e:  # the test shows it
            said = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(said), file=out, flush=True)
    os._exit(0)


main()
