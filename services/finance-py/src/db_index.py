"""Records by what they are about, so that a question about one invoice or one payment never walks through all of them under the
service lock (P31). A dict like any other; the index follows every record that is put. Nothing here is stored: it is built
again from the log at every start."""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional


def _named(kind: str, *values: Any) -> list[tuple[str, str]]:
    return [(kind, v) for v in values if isinstance(v, str) and v]


def _part(rec: dict, key: str) -> dict:
    v = rec.get(key)
    return v if isinstance(v, dict) else {}


def receipt_keys(rec: dict) -> list:
    st, held, back = _part(rec, "stripe"), _part(rec, "held_compliance"), _part(rec, "returned") or _part(rec, "return")
    return [*_named("invoice", rec.get("invoice_id"), rec.get("reference_token"), st.get("names_invoice_id"),
                    held.get("attributed_invoice_id")),
            *_named("payment", st.get("payment_intent")), *_named("charge", st.get("charge")),
            *_named("belongs_to", rec.get("belongs_to")),
            *_named("ref", rec.get("bank_txn_ref_sha256"), st.get("balance_txn"), back.get("failure_txn"),
                    back.get("return_ref_sha256"), *(st.get("refund_txns") or ()))]


def page_keys(rec: dict) -> list:
    return [*_named("invoice", rec.get("invoice_id")), *_named("payment", rec.get("payment_intent"))]


def dispute_keys(rec: dict) -> list:
    return page_keys(rec)


KEYS: dict[str, Callable[[dict], list]] = {"receipts": receipt_keys, "stripe_sessions": page_keys,
                                           "stripe_disputes": dispute_keys, "disputes": dispute_keys}


class Indexed(dict):
    def __init__(self, keys: Callable[[dict], list]):
        super().__init__()
        self._keys, self._ids, self._was, self._place = keys, {}, {}, {}

    def __setitem__(self, k: str, rec: dict) -> None:
        self._place.setdefault(k, len(self._place))
        new, old = frozenset(self._keys(rec)), self._was.get(k, frozenset())
        for x in old - new:
            self._ids[x].discard(k)
            if not self._ids[x]:
                del self._ids[x]
        for x in new - old:
            self._ids.setdefault(x, set()).add(k)
        self._was[k] = new
        super().__setitem__(k, rec)

    def _refuse(self, *_: Any, **__: Any) -> Any:
        raise TypeError("a record is only ever put")

    __delitem__ = __ior__ = pop = popitem = clear = update = setdefault = _refuse

    def about(self, asked: Iterable[tuple], staged: Optional[dict] = None) -> list[dict]:
        """The records that carry any of these keys, in the order in which they were first put. ``staged``: the ones this
        operation is about to put, which count as put already."""
        asked = set(asked)
        ids = set().union(*(self._ids.get(x, ()) for x in asked)) if asked else set()
        out = [self[k] for k in sorted(ids, key=self._place.__getitem__) if not staged or k not in staged]
        if staged:
            place = {k: self._place.get(k, len(self._place) + n) for n, k in enumerate(staged)}
            mine = [k for k, rec in staged.items() if asked & set(self._keys(rec))]
            rows = [(self._place[k], self[k]) for k in ids if k not in staged] + [(place[k], staged[k]) for k in mine]
            out = [rec for _, rec in sorted(rows, key=lambda r: r[0])]
        return out
