"""The payment link through both services: this portal, and the real audit job (its log, files, links and routes) on one
disk. Finance and the mail are the job's own stand-ins. No server, no network."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pay as P
import pytest
from app import PortalApp
from helpers import FakeLegal, call, settings
from test_report_page import ON

AUDIT = Path(__file__).resolve().parents[2] / "audit-py"


@pytest.fixture
def world(tmp_path, monkeypatch):
    for p in (AUDIT / "src", AUDIT / "tests"):              # behind this service's own folders
        monkeypatch.syspath_prepend(str(p))
        sys.path.append(sys.path.pop(0))
    from test_06_real_parts import KEY, PORTAL, RealWorld
    w = RealWorld(tmp_path / "data")

    def job(req: httpx.Request) -> httpx.Response:
        sent = []

        async def receive():
            return {"type": "http.request", "body": req.content}

        async def send(m):
            sent.append(m)
        headers = [(k.lower().encode(), v.encode()) for k, v in req.headers.items()]
        asyncio.run(w.office.portal({"type": "http", "method": req.method, "path": req.url.path, "headers": headers},
                                    receive, send))
        return httpx.Response(sent[0]["status"], headers=sent[0]["headers"], content=sent[1]["body"])

    env = {**ON, "PORTAL_REPORT_LINK_KEY": KEY.decode(), "PORTAL_REPORT_TOKEN": PORTAL}
    portal = PortalApp(settings(**env), FakeLegal(), pay=P.PayClient(
        ON["PORTAL_REPORT_URL"], PORTAL, transport=httpx.MockTransport(job)))
    yield w, portal
    w.close()


def test_from_the_mail_to_stripe_and_after_the_payment(world):
    from standins import order, pay_tokens
    w, portal = world
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="PAYMENT")
    desk.tick()
    (token,) = pay_tokens(w)
    path = f"/pay/{token}"
    asked = w.count["finance.status"]
    assert call(portal, "GET", path).status == 200 and w.count["finance.status"] == asked
    r = call(portal, "POST", path)
    assert r.status == 303 and r.headers["location"] == "https://checkout.stripe.com/c/pay/inv-1/1"
    w.always["finance.status"] = "silent"
    assert call(portal, "POST", path).status == 503
    w.always.clear()
    w.invoice(desk, job)["page"] = "being_paid"
    assert "on its way" in call(portal, "POST", path).text
    w.pay(w.invoice(desk, job))
    r = call(portal, "POST", path)
    assert r.status == 200 and "We have received your payment" in r.text
    assert call(portal, "GET", path).status == 404
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and w.invoice(desk, job)["pages"] == 1
