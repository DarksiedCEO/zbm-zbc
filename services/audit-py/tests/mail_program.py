"""The mail provider in Python: Resend's ``POST /emails`` as far as this service uses it. Written down from its public
documents and from finance-py's ``resend_receipts.py``; the real one was never asked. Made-up addresses only."""

from __future__ import annotations

import json

import httpx

KEY = "test-mail-key-do-not-use"
SENDER, REPLY = "Z Best Media <audit@example.com>", "answers@example.com"
DAY = 24 * 3600


class MailProgram:
    def __init__(self, clock):
        self.clock = clock  # the world's: the keys are forgotten after a day
        self.mails: list[dict] = []  # what really goes out
        self.keys: dict[str, tuple[bytes, str, float]] = {}
        self.faults: list[str] = []  # "silent", "lost", or a status; used up one by one
        self.always = ""
        self.refuses: set[str] = set()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def _no(self, status, name):
        return httpx.Response(status, json={"statusCode": status, "name": name, "message": "words"})

    def __call__(self, req: httpx.Request) -> httpx.Response:
        fault = self.faults.pop(0) if self.faults else self.always
        if fault == "silent":
            raise httpx.ConnectTimeout("no answer")
        if fault.isdigit():
            return self._no(int(fault), "rate_limit_exceeded" if fault == "429" else "restricted_api_key")
        if (req.method, req.url.path) != ("POST", "/emails"):
            return self._no(404, "not_found")
        if req.headers.get("authorization") != f"Bearer {KEY}":
            return self._no(403, "invalid_api_key")
        body, key, now = json.loads(req.content), req.headers["idempotency-key"], self.clock.counted()
        assert set(body) == {"from", "to", "reply_to", "subject", "text"} and len(key) <= 256
        known = self.keys.get(key)
        if known and now - known[2] < DAY:
            if known[0] != req.content:
                return self._no(409, "invalid_idempotent_request")
            answer = known[1]
        elif body["to"][0] in self.refuses:
            return self._no(422, "validation_error")
        else:
            answer = f"msg-{len(self.mails) + 1}"
            self.mails.append({**body, "key": key})
            self.keys[key] = (req.content, answer, now)
        if fault == "lost":
            raise httpx.ReadTimeout("the answer is lost")
        return httpx.Response(200, json={"id": answer})

    def to(self, address: str, subject: str = "") -> list[dict]:
        return [m for m in self.mails if m["to"] == [address] and subject in m["subject"]]
