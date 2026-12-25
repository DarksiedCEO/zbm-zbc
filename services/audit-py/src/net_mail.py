"""The mail provider: Resend's ``POST /emails``, one message to one address, with an ``Idempotency-Key``.

Within a day the same key with the same bytes is the same mail, so a message whose answer was lost is sent again as it
was saved. A yes means that the provider took the message, not that it arrived: a bounce is not heard here.

A refused key of ours, a quota or a rate is a wrong setting or a bad hour: it says nothing about the message, so it is
silence with a word, never a no. Its words are written down from the provider's documents and finance-py's
``resend_receipts.py``; no real provider was asked."""

from __future__ import annotations

import re
import threading

import httpx

import mail_texts
from net import Net
from net_detection import reason_of
from ports import No, Silent, code

SEND_S = 20.0
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_SENDER = re.compile(r"[^<>\r\n]{1,100} <[^<>\s@]+@[^<>\s@]+>\Z")
_ADDRESS = re.compile(r"[^<>\s@]+@[^<>\s@]+\.[^<>\s@]+\Z")


class HttpMail:
    def __init__(
        self,
        base_url: str,
        key: str,
        sender: str,
        portal_origin: str,
        reply_to: str,
        link_days: int = 30,
        transport: httpx.BaseTransport | None = None,
        cut: threading.Event | None = None,
    ):
        if not _SENDER.match(sender):
            raise ValueError("the sender must be: Name <address>")
        if not _ADDRESS.match(reply_to):  # every message says "Answer this mail": somebody must read the answers
            raise ValueError("AUDIT_MAIL_REPLY_TO must be the address whose mails somebody reads")
        if not portal_origin.startswith("https://") or portal_origin.count("/") != 2:
            raise ValueError("the portal's origin must be https://<host>, without a path")
        self._net = Net(base_url, {"Authorization": f"Bearer {key}"}, transport, cut=cut)
        self._sender, self._reply, self._origin, self._days = sender, reply_to, portal_origin, link_days

    def close(self) -> None:
        self._net.close()

    def compose(self, kind: str, data: dict) -> dict[str, str]:
        """What is saved with the message before its first try: the same bytes go out at each later one."""
        return {
            "from": self._sender,
            "reply_to": self._reply,
            **mail_texts.compose(kind, data, self._origin, self._days),
        }

    def send(self, key: str, body: dict) -> dict:
        mail = {k: body[k] for k in ("from", "reply_to", "subject", "text")} | {"to": [body["to"]]}
        a = self._net.ask("POST", "/emails", body=mail, limit=SEND_S, headers={"Idempotency-Key": key})
        if a.status == 200:
            got = a.object().get("id")
            if not isinstance(got, str) or not _ID.match(got):
                raise Silent("UNREADABLE")
            return {"message_id": got}
        word = code((reason_of(a, "name", any_word=True) or "").upper())
        if a.status == 409 and word == "INVALID_IDEMPOTENT_REQUEST":
            raise No("KEY_USED")  # it took another message under this key
        if a.status in (400, 422, 451):
            raise No("MESSAGE_REFUSED")  # the address, or the message itself
        raise Silent(f"MAIL_ANSWERS_{a.status}")
