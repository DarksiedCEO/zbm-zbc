"""finance-py's routes for this caller (its ``api.py`` NAMED_ROUTES, ``svc_audit_desk.py``, ``svc_stripe.py``): the
draft of one invoice, its payment page, what is true about its money, and whether a draft was made.

Finance gives a refusal as reason items with a code. Every code it can give here is in exactly one of three groups. Some
refusals are only a sentence; a sentence is never read. A no about money is only ever in a status that was read whole: a
refused token, a missing route or an answer that breaks off says nothing about money.

Two questions are here before Finance has their routes (INTERFACES.md): ``close_pages`` and ``changes``. Until then their
answer is the refusal ``CLOSE_NOT_OFFERED_YET`` or ``CHANGES_NOT_OFFERED_YET``."""

from __future__ import annotations

from typing import Any

import httpx

from net import Answer, Net
from ports import No, NotYet, Silent, code

# Finance's own waits: for a status 5 s for its turn, 8 s for Stripe, 20 s for a page that is over; for a page 30 s for its
# turn, then Compliance, Legal and Stripe one after the other
STATUS_S, DRAFT_S, PAGE_S, REPLACE_S, CLOSE_S, READ_S = 60.0, 60.0, 60.0, 90.0, 60.0, 15.0
ANSWER_MAX = 256 * 1024

# it ends by itself; the same question is asked again
BY_ITSELF = frozenset({"DEPENDENCY_UNAVAILABLE", "COMPLIANCE_NOT_ACTIVATED", "DISPUTE_OPEN"})
# Andre sets something at Finance, then it goes on by itself
ANDRE = frozenset({"RULES_NOT_IN_FORCE", "CARD_DISABLED"})
# the same question gets the same answer: it stands until Andre says continue
FINAL = frozenset(
    {
        "LEGAL_NOT_CURRENT",
        "AMOUNT_OUT_OF_RANGE",
        "JOURNAL_INVALID",
        "ENTITY_MIX",
        "CARD_NOT_ALLOWED",
        "STRIPE_NOT_ALLOWED",
        "BANNED_WORD",
        "RECURRING_INCOMPLETE",
    }
)
MISSING = (403, 404, 405)  # what Finance says to this caller about a route it does not have


def codes(a: Answer) -> list[str]:
    """The reason codes of a refusal, without the suffix that names a dependency. Empty: there are none to read."""
    try:
        body = a.json()
    except Silent:
        return []
    items = body.get("reasons") if isinstance(body, dict) else None
    said = [r.get("code") for r in items if isinstance(r, dict)] if isinstance(items, list) else []
    return [c.partition(":")[0] for c in said if isinstance(c, str)]


def meaning(said: list[str], sentence: No | Silent) -> No | NotYet | Silent:
    """Of several reasons the one that needs the most counts. A word nobody knows is no answer."""
    for c in said:
        if c in FINAL:
            return No(c)
    for c in said:
        if c not in BY_ITSELF | ANDRE:
            return Silent(code(c))
    for c in said:
        if c in ANDRE:
            return NotYet(c)
    return Silent(said[0]) if said else sentence


class HttpFinance:
    def __init__(self, base_url: str, token: str, caller: str, transport: httpx.BaseTransport | None = None):
        headers = {"Authorization": f"Bearer {token}", "X-FIN-Caller-Token": caller}
        self._net = Net(base_url, headers, transport)

    def close(self) -> None:
        self._net.close()

    def _ask(self, method: str, path: str, limit: float, body: Any = None, *, conflict: No | Silent | None = None) -> dict:
        """``conflict``: what a refusal without a code means here. Without it no refusal is an answer (a read)."""
        a = self._net.ask(method, "/fin/v1/" + path, body=body, limit=limit, max_bytes=ANSWER_MAX)
        if a.status in (200, 201):
            return a.object()
        if conflict is not None and a.status in (409, 422):
            raise meaning(codes(a), conflict)
        raise Silent(f"FINANCE_ANSWERS_{a.status}")

    def draft(self, request_id: str, body: dict) -> dict:
        """The invoice this request made, now or before. Its figures are read in the status, not here."""
        answer = self._ask(
            "POST", "invoices", DRAFT_S, {"request_id": request_id, **body}, conflict=No("DRAFT_REFUSED_BY_FINANCE")
        )
        made = answer.get("invoice")
        if not isinstance(made, dict) or answer.get("request_id") != request_id or made.get("client_id") != body["client_id"]:
            raise Silent("UNREADABLE")
        return {"invoice_id": made.get("invoice_id"), "content_sha256": made.get("content_sha256")}

    def page(self, request_id: str, invoice_id: str) -> dict:
        body = {"request_id": request_id}
        return self._page(f"invoices/{invoice_id}/stripe-checkout", PAGE_S, body, invoice_id)

    def replace(self, request_id: str, invoice_id: str) -> dict:
        body = {"request_id": request_id, "reason": "WRONG_ADDRESS"}
        return self._page(f"invoices/{invoice_id}/stripe-checkout/replace", REPLACE_S, body, invoice_id)

    def _page(self, path: str, limit: float, body: dict, invoice_id: str) -> dict:
        """A refusal without a code (money was seen, he has just paid, the page is over) says less than the next status."""
        answer = self._ask("POST", path, limit, body, conflict=Silent("PAGE_REFUSED_FOR_NOW"))
        page = answer.get("checkout")
        if (
            not isinstance(page, dict)
            or (page.get("invoice_id"), page.get("status")) != (invoice_id, "open")
            or answer.get("request_id") != body["request_id"]
        ):
            raise Silent("UNREADABLE")
        return {"url": page.get("url")}

    def status(self, invoice_id: str) -> dict:
        """As Finance states it; the worker takes it whole or not at all (``worker._status_form``)."""
        return self._ask("POST", f"invoices/{invoice_id}/audit-status", STATUS_S, {})

    def find(self, request_id: str) -> dict:
        return self._ask("GET", f"audit-desk/drafts/{request_id}", READ_S)

    def close_pages(self, request_id: str, invoice_id: str) -> dict:
        path, body = f"invoices/{invoice_id}/stripe-checkout/close", {"request_id": request_id}
        answer = self._offered("POST", path, CLOSE_S, "CLOSE_NOT_OFFERED_YET", body)
        if (answer.get("request_id"), answer.get("invoice_id")) != (request_id, invoice_id):
            raise Silent("UNREADABLE")
        return {"pages": answer.get("pages")}

    def changes(self, after: str | None = None) -> dict:
        """Which invoices of this caller something happened to since then: only ids, a reason to look, never a yes."""
        body = {} if after is None else {"after": after}
        answer = self._offered("POST", "audit-desk/changes", READ_S, "CHANGES_NOT_OFFERED_YET", body)
        ids, cursor, more = answer.get("invoices"), answer.get("cursor"), answer.get("more")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise Silent("UNREADABLE")
        if not isinstance(cursor, str) or not isinstance(more, bool):
            raise Silent("UNREADABLE")
        return {"invoices": ids, "cursor": cursor, "more": more}

    def _offered(self, method: str, path: str, limit: float, missing: str, body: dict) -> dict:
        """No such route is a no with its own word: the token was good a moment ago, for the status."""
        a = self._net.ask(method, "/fin/v1/" + path, body=body, limit=limit, max_bytes=ANSWER_MAX)
        if a.status == 200:
            return a.object()
        if a.status in MISSING:
            raise No(missing)
        if a.status in (409, 422):
            why = meaning(codes(a), No("REFUSED_BY_FINANCE"))
            raise No(why.code) if isinstance(why, NotYet) else why
        raise Silent(f"FINANCE_ANSWERS_{a.status}")
