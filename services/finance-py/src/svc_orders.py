"""
One order, one price (red team wave 2, K5). An order is billed once, whoever drafts and by whichever acceptance link: the issued
invoices of one order for the same line of work together never exceed the price of its SOW. Legal says which order a SOW was
accepted for and what it costs. The one place of this rule. What decides is Andre's approval: the rule is asked there under the
lock that also issues, so of two drafts the second one always meets the first as issued. A draft bills nobody and stands in
nobody's way; at the draft the rule only says early what the approval would say.
"""

from __future__ import annotations

import unicodedata

import money as M
from errors import Conflict, Unavailable
from ports import SowPrice
from service import Gather

AUDIT_DESK = "audit_desk"


def order_number(text: str | None) -> str | None:
    """An order number as a person reads it: no difference in case, form, spaces or characters nobody can see (P26)."""
    if not isinstance(text, str):
        return None
    seen = "".join(c for c in unicodedata.normalize("NFKC", text) if c.isspace() or not (
        unicodedata.category(c) in ("Cf", "Cc") or 0xFE00 <= ord(c) <= 0xFE0F))
    return unicodedata.normalize("NFKC", " ".join(seen.split()).casefold()) or None


def sow_version(ref: dict) -> str:
    return ref["version"] if isinstance(ref["version"], str) else f"{ref['version']}.0"


def _ref(x: dict) -> tuple:
    r = x["legal_ref"]
    return r["doc_id"], sow_version(r), r["doc_sha256"], r["acceptance_id"]


def _codes(x: dict) -> dict:
    out: dict = {}
    for ln in x["lines"]:
        out[ln["line_code"]] = out.get(ln["line_code"], M.ZERO) + M.D(ln["amount"])
    return out


class OrdersMixin:

    def _order_mates(self, new: dict) -> list[dict]:
        """The client's other ZBM service invoices for the same line of work that were issued and not voided, paid or not,
        whatever their order. Under the lock."""
        if new["entity"] != "zbm" or new["kind"] != "service":
            return []
        return [x for x in self.db["invoices"].values() if x["invoice_id"] != new["invoice_id"] and x["entity"] == "zbm"
                and x["kind"] == "service" and x["status"] not in ("draft", "void") and x["client_id"] == new["client_id"]
                and set(_codes(x)) & set(_codes(new))]

    def _ask_orders(self, g: Gather, new: dict, own: bool = False) -> dict:
        """{SOW reference: what Legal says of it}, for this invoice and every one it could double. Alone, it can double nothing,
        and Legal is asked only for its number (``own``), to write it down. Outside the lock."""
        if new["entity"] != "zbm" or new["kind"] != "service":
            return {}
        with self.lock:
            mates = self._order_mates(new)
        refs = dict.fromkeys(_ref(x) for x in (new, *mates)) if mates or own else {}
        legal = self.ports.legal
        return {k: g.call("legal_37", "sow_price", (new["client_id"], *k), lambda k=k: legal.sow_price(new["client_id"], *k),
                          SowPrice(False)) for k in refs}

    def _order_rule(self, new: dict, said: dict) -> None:
        """Refuses (409) an invoice that would bill an order again, and names the invoices in the way; 503 when Legal has not said which orders these are. An invoice of
        the audit desk is always the whole price in one: it stands beside no other one of its order. Under the lock."""
        mates = self._order_mates(new)
        once = [x for x in mates if x["legal_ref"]["acceptance_id"] == new["legal_ref"]["acceptance_id"]
                and AUDIT_DESK in (x.get("drafted_by"), new.get("drafted_by"))]
        if once:
            raise self._billed_already(once)          # one acceptance: nothing to ask Legal
        if any(_ref(x) not in said or not said[_ref(x)].available for x in (new, *mates) if mates):
            raise Unavailable("Legal (37) has not said for which order this SOW was accepted; ask again")

        def same(x: dict) -> bool:
            a, b = _ref(x), _ref(new)
            na, nb = order_number(said[a].sow_number), order_number(said[b].sow_number)
            return a[3] == b[3] or (na == nb if na and nb else a[:2] == b[:2])
        mates = [x for x in mates if same(x)]
        if not mates:
            return
        price = said[_ref(new)].price
        if price is None or AUDIT_DESK in {x.get("drafted_by") for x in (new, *mates)}:
            raise self._billed_already(mates)
        for code, amount in _codes(new).items():
            if amount + M.total(_codes(x).get(code, M.ZERO) for x in mates) > M.D(price):
                raise self._billed_already([x for x in mates if code in _codes(x)], f"; together they would be more than the {price} "
                                           f"its SOW says for {code}")

    @staticmethod
    def _billed_already(there: list[dict], why: str = "") -> Conflict:
        names = ", ".join(f"{x['invoice_id']} ({x['status']}, {x['total']})" for x in there[:3])
        more = f" and {len(there) - 3} more" if len(there) > 3 else ""
        return Conflict(f"this accepted SOW already has an invoice: {names}{more}{why}. If that one is right, reject this draft; if it "
                        "is wrong, Andre voids it first and then this one can be issued")
