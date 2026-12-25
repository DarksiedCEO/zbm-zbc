"""seo-py's desk routes (``svc_site_orders.py`` there): is this the client's own site, can our crawler read it, one paid
crawl, its page. seo-py asks Finance and Compliance itself before it lets a crawl begin.

A word that is not listed here is no answer, never a no."""

from __future__ import annotations

import hashlib
from datetime import timedelta

import httpx

from net import MIB, Net
from ports import SITE_SETUP, No, NotYet, Silent, code

LOOK_S, ASK_S, PAGE_S, READY_S = 60.0, 30.0, 60.0, 10.0
PAGE_MAX = 5 * MIB  # what the portal shows
HOUR = timedelta(hours=1)
WAIT = {
    "COMPLIANCE_NOT_ACTIVATED": HOUR,
    "KILLED_GLOBAL": HOUR,
    "KILLED_WRITE": HOUR,
    "KILLED_TENANT": HOUR,
    "KILLED_CAPABILITY": HOUR,
    "INVOICE_HELD": HOUR,
}
# the same question gets the same answer: Andre decides
NO = frozenset(
    {
        "SITE_NOT_THIS_CLIENTS",
        "SITE_LEADS_ELSEWHERE",
        "SITE_NOT_PROVEN",
        "INVOICE_NOT_FOUND",
        "INVOICE_ENTITY_MISMATCH",
        "INVOICE_TENANT_MISMATCH",
        "INVOICE_CURRENCY_UNSUPPORTED",
        "INVOICE_NOT_PAID",
        "INVOICE_REFUNDED",
        "INVOICE_USED_FOR_ANOTHER_SITE",
        "TOO_MANY_CRAWLS",
        "REQUEST_ID_REUSED",
        "NO_RESULT",
    }
)


class HttpSeo:
    def __init__(self, base_url: str, token: str, caller_token: str, transport: httpx.BaseTransport | None = None):
        self._net = Net(base_url, {"Authorization": f"Bearer {token}", "X-SEO-Caller-Token": caller_token}, transport)

    def close(self) -> None:
        self._net.close()

    def _ask(self, path: str, body: dict, limit: float, max_bytes: int = MIB):
        a = self._net.ask("POST", f"/seo/v1/site-orders{path}", body=body, limit=limit, max_bytes=max_bytes, reasons=True)
        if a.status in (200, 201):
            return a
        try:
            word = code(a.object().get("detail"))
        except Silent:
            word = ""
        if word in WAIT:
            raise NotYet(word, WAIT[word])
        if word in SITE_SETUP:
            raise NotYet(word, HOUR)
        if word in NO and a.status < 500:
            raise No(word)
        raise Silent("NO_ANSWER" if a.status >= 500 else f"SEO_ANSWERS_{a.status}")

    def ready(self, limit: float | None = None) -> dict:
        return self._ask("/ready", {}, limit or READY_S).object()

    def domain(self, client: str, site: str) -> dict:
        """Did he show that the site is his? ``line`` is what he has to put there."""
        return self._ask("/proof", {"client_id": client, "site": site}, LOOK_S).object()

    def look(self, client: str, site: str, limit: float | None = None) -> dict:
        return self._ask("/look", {"client_id": client, "site": site}, limit or LOOK_S).object()

    def audit(self, request_id: str, client: str, site: str, invoice: str) -> dict:
        """The same request id is the same crawl, however often it is asked."""
        body = {"request_id": request_id, "client_id": client, "site": site, "invoice_id": invoice}
        return self._ask("/crawl", body, ASK_S).object()

    def document(self, client: str, audit_id: str) -> bytes:
        a = self._ask("/document", {"client_id": client, "order_id": audit_id}, PAGE_S, PAGE_MAX)
        if hashlib.sha256(a.body).hexdigest() != a.headers.get("X-Report-SHA256"):
            raise Silent("UNREADABLE")
        return a.body
