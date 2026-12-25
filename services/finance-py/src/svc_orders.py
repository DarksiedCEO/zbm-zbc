"""
One order, one price (red team wave 2, K5). An order is billed once, whoever drafts and by whichever acceptance link: the issued
invoices of one order for the same line of work together never exceed the price of its SOW. Legal says which order a SOW was
accepted for and what it costs. The one place of this rule. What decides is Andre's approval: the rule is asked there under the
lock that also issues, so of two drafts the second one always meets the first as issued. A draft bills nobody and stands in
nobody's way; at the draft the rule only says early what the approval would say.

And no single invoice, of whatever kind and department, is higher than the price its client signed (Andre, 2026-12-25). Where
Legal can name no price nothing is guessed and nothing is refused for it: the invoice says what is missing (``price_check``), so
Andre reads it before he approves.
"""

from __future__ import annotations

import unicodedata

import money as M
import reasons as R
from errors import Conflict, Unavailable
from ports import SowPrice
from service import Gather, Refused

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


def is_sow(ref: dict) -> bool:
    """The agreements that carry a price: Legal's ``sow`` and ``sow_*``. An MSA or an insertion order has none Legal can name."""
    return ref["doc_id"] == "sow" or ref["doc_id"].startswith("sow_")


def _ref(x: dict) -> tuple:
    r = x["legal_ref"]
    return r["doc_id"], sow_version(r), r["doc_sha256"], r["acceptance_id"]


def _codes(x: dict) -> dict:
    out: dict = {}
    for ln in x["lines"]:
        out[ln["line_code"]] = out.get(ln["line_code"], M.ZERO) + M.D(ln["amount"])
    return out


class OrdersMixin:

    _sow_ref = staticmethod(_ref)

    def _order_mates(self, new: dict) -> list[dict]:
        """The client's other ZBM service invoices for the same line of work that were issued and not voided, paid or not,
        whatever their order. Under the lock."""
        if new["entity"] != "zbm" or new["kind"] != "service":
            return []
        return [x for x in self.db["invoices"].values() if x["invoice_id"] != new["invoice_id"] and x["entity"] == "zbm"
                and x["kind"] == "service" and x["status"] not in ("draft", "void") and x["client_id"] == new["client_id"]
                and set(_codes(x)) & set(_codes(new))]

    def _ask_orders(self, g: Gather, new: dict, own: bool = True) -> dict:
        """{SOW reference: what Legal says of it}, for this invoice, whatever its kind, and every one it could double. ``own``
        False: Legal was asked about this one's price just now. Outside the lock."""
        if new["entity"] != "zbm":
            return {}
        with self.lock:
            mates = self._order_mates(new)
        refs = dict.fromkeys(_ref(x) for x in (new, *mates) if x is not new or mates or own and is_sow(new["legal_ref"]))
        legal = self.ports.legal
        return {k: g.call("legal_37", "sow_price", (new["client_id"], *k), lambda k=k: legal.sow_price(new["client_id"], *k),
                          SowPrice(False)) for k in refs}

    def _signed_price(self, new: dict, said: dict) -> dict | None:
        """No single invoice is higher than the price its client signed: refused (409). Else what this was held against:
        {signed_price, missing}; ``missing`` says why there is no price to hold it against. None: a ZBC deposit. Under the lock."""
        if new["entity"] != "zbm":
            return None
        ref, total = new["legal_ref"], M.total(_codes(new).values())
        name, ans = f"{ref['doc_id']} {sow_version(ref)}", said.get(_ref(new))
        price = ans.price if ans is not None and ans.available else self._price_known(new)
        if not is_sow(ref):
            missing = f"{ref['doc_id']} is no SOW: Legal names a price only for a SOW"
        elif price is None and ans is not None and ans.unreadable:
            missing = f"Legal (37) answered, but nothing in its answer says what {name} costs"
        elif price is None and (ans is None or not ans.available):
            missing = "Legal (37) has not answered; it is asked again at the approval"
        elif price is None and not ans.accepted:
            missing = f"Legal (37) shows Finance no accepted {name} of this client"
        elif price is None:
            missing = f"Legal (37) can read no price in {name}: its price variable is missing, there twice, or no plain dollar amount"
        elif total > M.D(price):
            raise Refused("this invoice is higher than the price the client signed", [R.item(
                "AMOUNT_OUT_OF_RANGE", f"it says {M.fmt(total)}, and the client signed {price} in {name}. To bill more, the client "
                "signs a new agreement: a new SOW with the new price, sent and accepted through his acceptance link; then draft the "
                "invoice under that one")])
        else:
            return {"signed_price": price, "missing": None}
        return {"signed_price": None, "missing": missing}

    @staticmethod
    def _price_known(x: dict) -> str | None:
        """The price Legal named when this was drafted: the text is fixed by its hash, so it still is the signed price."""
        return (x.get("price_check") or {}).get("signed_price")

    def _legal_owes(self, inv: dict, said: dict) -> bool:
        """At the approval: is an answer of Legal missing without which nobody knows what this may cost, or what it doubles? An
        answer that names no price is no silence: it goes through, and ``price_check`` says so."""
        own = _ref(inv)
        return any(not a.available and not (k == own and len(said) == 1 and (a.unreadable or self._price_known(inv)))
                   for k, a in said.items())

    def _order_rule(self, new: dict, said: dict) -> dict | None:
        """What may be billed against one signed order. A single invoice: ``_signed_price``, whose finding is returned. Together:
        refuses (409) an invoice that would bill an order again, and names the invoices in the way; 503 when Legal has not said
        which orders these are. An invoice of the audit desk is always the whole price in one: it stands beside no other one of
        its order. Under the lock."""
        check = self._signed_price(new, said)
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
            return check
        price = said[_ref(new)].price
        if price is None or AUDIT_DESK in {x.get("drafted_by") for x in (new, *mates)}:
            raise self._billed_already(mates)
        for code, amount in _codes(new).items():
            if amount + M.total(_codes(x).get(code, M.ZERO) for x in mates) > M.D(price):
                raise self._billed_already([x for x in mates if code in _codes(x)], f"; together they would be more than the {price} "
                                           f"its SOW says for {code}")
        return check

    @staticmethod
    def _billed_already(there: list[dict], why: str = "") -> Conflict:
        names = ", ".join(f"{x['invoice_id']} ({x['status']}, {x['total']})" for x in there[:3])
        more = f" and {len(there) - 3} more" if len(there) > 3 else ""
        return Conflict(f"this accepted SOW already has an invoice: {names}{more}{why}. If that one is right, reject this draft; if it "
                        "is wrong, Andre voids it first and then this one can be issued")
