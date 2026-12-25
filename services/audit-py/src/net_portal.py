"""Does the client portal open our links? Asked before an invoice goes out, because a client who has paid would otherwise
be the first to find a 404.

The desk makes a link that belongs to nothing, signs it with the real key and opens it at the portal's public address, as
a client would. A portal that is set up right takes the link for one of ours and asks this desk about it; the desk
knows its own question (``Knock``) and answers that the link has ended. The client side of it shows the ordinary page for a
link that is over: nothing of anybody. So the proof is not what the portal says but that the question came: it has the
same key, this desk's address, and the token this desk takes from it. Then the page Stripe sends clients back to must
be there. No store, no client and no other service is touched."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable

import httpx

import link_tag
from net import Answer, Net
from ports import Silent

BACK = "/pay/back"  # the portal's page for everybody who comes from Stripe (client-portal-py ``pay.py``)
ROUND = (("GET", "/report/"), ("GET", "/pay/"), ("POST", "/pay/"))  # the report, the page with the button, the button
ASK_S = 20.0  # the portal itself gives this desk less
PORTAL_WRONG = frozenset({"PORTAL_PAGES_OFF", "PORTAL_LINK_KEY_DIFFERS", "PORTAL_CANNOT_ASK_THE_DESK"})


def _by_the_portal(a: Answer) -> bool:
    """The portal's own page, by a header that all of them have. The host in front of it answers 404 and 503, too, while a
    new version starts; that is a silence and must close no payment page."""
    return a.headers.get("cross-origin-opener-policy") == "same-origin" and "x-robots-tag" in a.headers


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "replace")).digest()


class Knock:
    """The links this desk made to test the portal. The worker's thread makes one and waits; the portal's question about it
    comes in on another. Nothing here takes the desk's own lock, which the worker holds meanwhile."""

    MOST = 8

    def __init__(self) -> None:
        self._lock, self._out = threading.Lock(), {}

    def made(self, key: bytes) -> str:
        token = link_tag.mint(key)
        with self._lock:
            while len(self._out) >= self.MOST:
                self._out.pop(next(iter(self._out)))
            self._out[_digest(token)] = False
        return token

    def is_ours(self, token: str) -> bool:
        """The portal asks about this link: true, and remembered, when it is a test of ours."""
        with self._lock:
            ours = _digest(token) in self._out
            if ours:
                self._out[_digest(token)] = True
            return ours

    def came(self, token: str) -> bool:
        with self._lock:
            return self._out.pop(_digest(token), False)


class HttpPortal:
    def __init__(
        self,
        origin: str,
        link_key: bytes,
        knock: Knock,
        transport: httpx.BaseTransport | None = None,
        cut: threading.Event | None = None,
    ):
        self.origin, self._key, self._knock = origin.rstrip("/"), link_key, knock
        self._net = Net(self.origin, {}, transport, cut=cut)
        self.heard: Callable[[], bool] = lambda: True  # ``rounds.py``: False while the way in may be closed

    def close(self) -> None:
        self._net.close()

    def wrong(self, limit: float | None = None) -> list[str]:
        """What a client would find closed: a word of ``PORTAL_WRONG``, or nothing."""
        until = time.monotonic() + (limit or 3 * ASK_S)
        a = self._net.ask("GET", BACK, limit=min(ASK_S, until - time.monotonic()), reasons=True)
        if a.status == 404 and _by_the_portal(a):  # it has none of our pages: its three settings are missing
            return ["PORTAL_PAGES_OFF"]
        if a.status != 200:
            raise Silent(f"PORTAL_ANSWERS_{a.status}")
        for method, path in ROUND:
            wrong = self._one(method, path, until)
            if wrong:
                return [wrong]
        return []

    def _one(self, method: str, path: str, until: float) -> str | None:
        """One of the three doors a client uses. Right is: the question came to this desk, and the desk's answer (this link
        is over) came back to him as the portal's page for that."""
        token = self._knock.made(self._key)
        try:
            left = max(1.0, min(ASK_S, until - time.monotonic()))
            a = self._net.ask(method, path + token, limit=left, reasons=True)
        finally:
            came = self._knock.came(token)
        if a.status == 404 and _by_the_portal(a):  # without a question it refused at its own door: it holds another key
            return None if came else "PORTAL_LINK_KEY_DIFFERS"
        if a.status == 503 and _by_the_portal(a):  # the link was good; the question or its answer did not arrive
            if not self.heard():  # a backup, or a start: our own door was shut
                raise Silent("PORTAL_ANSWERS_503")
            return "PORTAL_CANNOT_ASK_THE_DESK"
        raise Silent(f"PORTAL_ANSWERS_{a.status}")
